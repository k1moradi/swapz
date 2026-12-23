#!/usr/bin/env python3
"""Qualify zswap stored-then-evicted writeback through the active swap area.

Stock Linux keeps compressed pages in zswap RAM and, under pressure, writes
the coldest ones back as ordinary 4 KiB swap WRITEs. This owner-run helper
proves that route end to end on whichever swap area is already active: zswap
accepts pages, evicts them to swapz, serves recent pages from RAM and returns
every byte. It never calls swapon, swapoff or mkswap, never creates or removes
a mapper, never writes a block device and never changes zswap parameters.

A run against an ordinary partition (--expect raw) executes the identical
workload, so the lower-device traffic of both backings can be compared.

Exit status: 0 PASS, 1 FAIL after the workload started, 2 BLOCKED before it.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import importlib.util
import json
import mmap
import os
from pathlib import Path
import re
import select
import signal
import struct
import subprocess
import sys
import time

PAGE_BYTES = 4096
MIB = 1024 * 1024
WORKERS = 2
RANDOM_BYTES = 1024
WORDS = (PAGE_BYTES - RANDOM_BYTES) // 8
WORD_MASK = (1 << 64) - 1
# One page in eight is full entropy: zswap cannot shrink it, swapz stores RAW.
ENTROPY_STRIDE = 8
# The second generation rewrites one page in three, so stale slots are reused.
REWRITE_STRIDE = 3
MIN_WRITEBACK_MIB = 32
MIN_AVAILABLE_MIB = 1024
SETTLE_SECONDS = 30.0
RESULT_PREFIX = "ZSWAP_COOPERATION_RESULT="
MEMORY_STAT_KEYS = ("zswpin", "zswpout", "zswpwb")
# Bounded per-segment ownership proofs can exceed the kernel's 10 ms notice.
# It is reported as a count; every other swapz warning still fails the run.
WORKER_CPU_NOTICE = re.compile(
    r"workqueue: swapz_worker \[dm_swapz\] hogged CPU for >[0-9]+us "
    r"[0-9]+ times, consider switching to WQ_UNBOUND")
HELPER_PATH = Path(__file__).resolve().parent / "qualify-primary-real-swap.py"


def load_helper(path: Path = HELPER_PATH):
    """Reuse the maintained cgroup, status and swap-inventory primitives."""
    name = "swapz_zswap_cooperation_helper"
    specification = importlib.util.spec_from_file_location(name, path)
    if specification is None or specification.loader is None:
        raise RuntimeError("maintained real-swap helper is unavailable")
    module = importlib.util.module_from_spec(specification)
    sys.modules[name] = module
    specification.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- page oracle

def page_generation(index: int, rewritten: bool) -> int:
    return 2 if rewritten and index % REWRITE_STRIDE == 0 else 1


def page_pattern(seed: bytes, generation: int, index: int) -> bytes:
    """Return deterministic structured or full-entropy page contents."""
    stream = hashlib.shake_256(
        seed + bytes((generation,)) + index.to_bytes(8, "little"))
    if index % ENTROPY_STRIDE == 0:
        return stream.digest(PAGE_BYTES)
    head = stream.digest(RANDOM_BYTES)
    base = int.from_bytes(head[:8], "little")
    step = 8 * (1 + head[8] % 64)
    return head + struct.pack(
        f"<{WORDS}Q", *((base + step * word) & WORD_MASK
                        for word in range(WORDS)))


def _emit(event: str, **fields) -> None:
    print(json.dumps({"event": event, **fields}, sort_keys=True,
                     separators=(",", ":")), flush=True)


def _verify(memory: mmap.mmap, seed: bytes, pages: int,
            rewritten: bool) -> dict:
    """Fault newest pages first: they are the ones zswap should still hold."""
    mismatched_pages = 0
    mismatched_bytes = 0
    for index in range(pages - 1, -1, -1):
        expected = page_pattern(seed, page_generation(index, rewritten), index)
        observed = memory[index * PAGE_BYTES:(index + 1) * PAGE_BYTES]
        if observed != expected:
            mismatched_pages += 1
            mismatched_bytes += sum(
                left != right for left, right in zip(observed, expected))
    return {"pages": pages, "mismatched_pages": mismatched_pages,
            "mismatched_bytes": mismatched_bytes}


def run_worker(seed_hex: str, memory_mib: int) -> int:
    if re.fullmatch(r"[0-9a-f]{32}", seed_hex) is None or \
            not 1 <= memory_mib <= 512:
        print("BLOCKED: invalid worker geometry", file=sys.stderr)
        return 2
    seed = bytes.fromhex(seed_hex)
    pages = memory_mib * MIB // PAGE_BYTES
    _emit("waiting", pid=os.getpid(), pages=pages)
    memory = None
    rewritten = False
    try:
        for line in sys.stdin:
            command = line.strip()
            started = time.monotonic()
            details = {"pages": pages}
            if command == "fill":
                memory = mmap.mmap(
                    -1, pages * PAGE_BYTES,
                    flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
                # Huge pages would hide per-page zswap decisions.
                memory.madvise(mmap.MADV_NOHUGEPAGE)
                for index in range(pages):
                    memory[index * PAGE_BYTES:(index + 1) * PAGE_BYTES] = \
                        page_pattern(seed, 1, index)
            elif command == "rewrite" and memory is not None:
                rewritten = True
                for index in range(0, pages, REWRITE_STRIDE):
                    memory[index * PAGE_BYTES:(index + 1) * PAGE_BYTES] = \
                        page_pattern(seed, 2, index)
            elif command == "verify" and memory is not None:
                details = _verify(memory, seed, pages, rewritten)
            elif command == "exit":
                return 0
            else:
                print("FAIL: unexpected worker command", file=sys.stderr)
                return 1
            _emit(command, seconds=round(time.monotonic() - started, 3),
                  **details)
    finally:
        if memory is not None:
            memory.close()
    print("FAIL: controller closed the command pipe", file=sys.stderr)
    return 1


# ------------------------------------------------------------ observations

def discover_backing(helper, expect: str, sys_block: Path = Path(
        "/sys/dev/block")) -> dict:
    """Identify the single active swap area without changing it."""
    rows = helper.read_swap_rows()
    if len(rows) != 1 or rows[0].device is None:
        raise helper.Blocked(
            "exactly one active block swap area is required for attribution")
    row = rows[0]
    device_directory = sys_block / f"{row.device[0]}:{row.device[1]}"
    name_path = device_directory / "dm/name"
    if not name_path.exists():
        if expect != "raw":
            raise helper.Blocked("active swap is not a swapz mapper")
        return {"kind": "raw", "path": row.path, "device": row.device,
                "lower": row.device, "mapper": None}
    if expect != "swapz":
        raise helper.Blocked("active swap is a mapper, not a raw partition")
    mapper = name_path.read_text(encoding="ascii").strip()
    slaves = sorted(entry.name for entry in
                    (device_directory / "slaves").iterdir())
    if len(slaves) != 1:
        raise helper.Blocked("swapz mapper must have exactly one lower device")
    lower_text = (device_directory / "slaves" / slaves[0] / "dev").read_text(
        encoding="ascii").strip()
    major, minor = (int(part) for part in lower_text.split(":"))
    # parse_status also refuses any target type other than swapz.
    status = helper.parse_status(helper._run(
        ["dmsetup", "status", mapper], timeout=10).stdout)
    if status["failed"] != 0 or status["error"] != 0:
        raise helper.Blocked("swapz target is already in a failed state")
    return {"kind": "swapz", "path": row.path, "device": row.device,
            "lower": (major, minor), "mapper": mapper}


def read_zswap_state(helper, parameters: Path = Path(
        "/sys/module/zswap/parameters")) -> dict:
    state = {}
    for name in ("enabled", "compressor", "max_pool_percent",
                 "accept_threshold_percent", "shrinker_enabled"):
        try:
            state[name] = (parameters / name).read_text(
                encoding="ascii").strip()
        except OSError as exc:
            raise helper.Blocked(f"zswap parameter {name} is unreadable") from exc
    if state["enabled"] != "Y":
        raise helper.Blocked("zswap is disabled; there is nothing to qualify")
    return state


def read_memory_stat(helper, cgroup: Path) -> dict[str, int]:
    values = {}
    for line in (cgroup / "memory.stat").read_text(
            encoding="ascii").splitlines():
        key, _separator, value = line.partition(" ")
        if key in MEMORY_STAT_KEYS:
            values[key] = int(value)
    if set(values) != set(MEMORY_STAT_KEYS):
        raise helper.Blocked("kernel lacks per-cgroup zswap counters")
    return values


def read_lower(device: tuple[int, int], sys_block: Path = Path(
        "/sys/dev/block")) -> dict[str, int]:
    fields = [int(value) for value in (
        sys_block / f"{device[0]}:{device[1]}/stat").read_text(
            encoding="ascii").split()]
    return {"read_requests": fields[0], "read_bytes": fields[2] * 512,
            "write_requests": fields[4], "write_bytes": fields[6] * 512}


def read_decompress_failures(path: Path = Path(
        "/sys/kernel/debug/zswap/decompress_fail")) -> int | None:
    try:
        return int(path.read_text(encoding="ascii"))
    except (OSError, ValueError):
        return None


def snapshot(helper, cgroup: Path, backing: dict) -> dict:
    observed = {"zswap": read_memory_stat(helper, cgroup),
                "lower": read_lower(backing["lower"]),
                "monotonic": time.monotonic()}
    if backing["kind"] == "swapz":
        status = helper.parse_status(helper._run(
            ["dmsetup", "status", backing["mapper"]], timeout=10).stdout)
        observed["swapz"] = {key: status[key] for key in (
            "logical_write", "logical_read", "physical_write",
            "physical_read", "failed", "error")}
    return observed


def settle(helper, cgroup: Path, backing: dict, guard) -> dict:
    """Let already submitted writeback reach the device before sampling.

    Other processes may keep the partition busy, so a missed quiet period is
    not a failure: evaluate() still requires the final counters to cover it.
    """
    deadline = time.monotonic() + SETTLE_SECONDS
    previous = snapshot(helper, cgroup, backing)
    quiet = 0
    while time.monotonic() < deadline:
        time.sleep(0.5)
        guard()
        current = snapshot(helper, cgroup, backing)
        unchanged = (current["zswap"]["zswpwb"] == previous["zswap"]["zswpwb"]
                     and current["lower"]["write_bytes"] ==
                     previous["lower"]["write_bytes"])
        quiet = quiet + 1 if unchanged else 0
        previous = current
        if quiet >= 2:
            break
    return previous


class KernelLog:
    """Follow new kernel messages as they appear.

    Comparing two ring-buffer snapshots fails once a chatty driver wraps the
    buffer during a long run. A reader positioned at the end sees every later
    record, and the kernel reports explicitly when it lost some.
    """

    MAX_WARNING_LEVEL = 4

    def __init__(self, path: str = "/dev/kmsg"):
        self.lines: list[str] = []
        self.lost = False
        self.descriptor = os.open(
            path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            os.lseek(self.descriptor, 0, os.SEEK_END)
        except OSError:
            os.close(self.descriptor)
            raise

    def poll(self) -> None:
        while True:
            try:
                record = os.read(self.descriptor, 8192)
            except BlockingIOError:
                return
            except OSError as exc:
                if exc.errno != errno.EPIPE:
                    raise
                # Overwritten before it was read; the next read continues.
                self.lost = True
                continue
            if not record:
                return
            header, _separator, message = record.decode(
                "utf-8", "replace").partition(";")
            if int(header.split(",", 1)[0]) & 7 <= self.MAX_WARNING_LEVEL:
                self.lines.append(message.split("\n", 1)[0].strip())

    def close(self) -> None:
        os.close(self.descriptor)


def split_kernel_messages(lines: list[str]) -> tuple[int, list[str]]:
    """Separate the known worker CPU notice from every other message."""
    unexpected = [line for line in lines
                  if WORKER_CPU_NOTICE.fullmatch(line.strip()) is None]
    return len(lines) - len(unexpected), unexpected


def difference(after: dict, before: dict) -> dict:
    return {group: {key: after[group][key] - before[group][key]
                    for key in after[group]}
            for group in ("zswap", "lower", "swapz") if group in after}


# --------------------------------------------------------------- evaluation

def evaluate(evidence: dict) -> list[str]:
    """Return every unmet requirement; an empty list is the only PASS."""
    problems = []

    def require(condition: bool, text: str) -> None:
        if not condition:
            problems.append(text)

    total = evidence["total"]
    zswap = total["zswap"]
    lower = total["lower"]
    writeback_bytes = zswap["zswpwb"] * PAGE_BYTES
    require(all(value >= 0 for group in total.values()
                for value in group.values()), "a counter moved backwards")
    require(zswap["zswpout"] > 0, "zswap never accepted a page")
    require(writeback_bytes >= MIN_WRITEBACK_MIB * MIB,
            "too little stored-then-evicted zswap writeback")
    require(zswap["zswpin"] > 0, "zswap never served a page from RAM")
    require(lower["write_bytes"] > 0, "no WRITE reached the backing partition")
    require(lower["read_bytes"] > 0, "no READ reached the backing partition")
    if evidence["backing"] == "swapz":
        swapz = total["swapz"]
        require(swapz["logical_write"] >= writeback_bytes,
                "swapz accepted fewer bytes than zswap wrote back")
        require(0 < swapz["physical_write"] < swapz["logical_write"],
                "swapz did not reduce the written bytes")
        require(lower["write_bytes"] >= swapz["physical_write"],
                "partition WRITE counters do not cover swapz WRITEs")
        require(swapz["logical_read"] > 0, "swapz served no swap-in")
        require(evidence["final_failed"] == 0 and
                evidence["final_error"] == 0, "swapz target reported a failure")
    require(evidence["verified_pages"] == evidence["expected_verified_pages"]
            and evidence["expected_verified_pages"] > 0,
            "byte verification is incomplete")
    require(evidence["mismatched_pages"] == 0 and
            evidence["mismatched_bytes"] == 0, "swapped-in bytes differ")
    require(evidence["oom_events"] == 0, "the workload cgroup hit OOM")
    require(evidence["decompress_failures"] in (0, None),
            "zswap reported a decompression failure")
    require(evidence["released"], "swap charge was not released after exit")
    require(not evidence["kernel_errors"], "kernel logged a relevant error")
    require(evidence["kernel_log_complete"], "kernel messages were lost")
    return problems


# --------------------------------------------------------------- controller

class Interrupted(RuntimeError):
    """A termination signal, raised so owned workers and cgroup are removed."""


def _interrupt(number, _frame) -> None:
    # One signal is enough: a second one must not interrupt the cleanup.
    for handled in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(handled, signal.SIG_IGN)
    raise Interrupted(f"signal {number}")


def install_interrupt_handlers() -> None:
    for handled in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(handled, _interrupt)


class Worker:
    def __init__(self, helper, index: int, memory_mib: int, cgroup: Path):
        seed = hashlib.blake2s(
            os.urandom(16) + bytes((index,)), digest_size=16).hexdigest()
        self.helper = helper
        self.buffer = b""
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve()),
             "--worker", seed, "--worker-mib", str(memory_mib)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=helper._safe_child_environment())
        try:
            # Move the worker before it allocates, so every page is charged.
            (cgroup / "cgroup.procs").write_text(
                f"{self.process.pid}\n", encoding="ascii")
        except OSError as exc:
            self.stop(cgroup)
            raise helper.QualificationFailure(
                "cannot move the worker into its cgroup") from exc

    def send(self, command: str) -> None:
        self.process.stdin.write(command.encode("ascii") + b"\n")
        self.process.stdin.flush()

    def receive(self, event: str, deadline: float, guard) -> dict:
        while b"\n" not in self.buffer:
            guard()
            if time.monotonic() >= deadline:
                raise self.helper.QualificationFailure(
                    f"worker phase {event} exceeded its deadline")
            readable, _w, _x = select.select(
                [self.process.stdout], [], [], 0.25)
            if not readable:
                continue
            block = os.read(self.process.stdout.fileno(), 4096)
            if not block:
                raise self.helper.QualificationFailure(
                    f"worker exited during {event}: "
                    f"status={self.process.wait(timeout=10)}")
            self.buffer += block
        line, self.buffer = self.buffer.split(b"\n", 1)
        record = json.loads(line)
        if record.get("event") != event:
            raise self.helper.QualificationFailure(
                f"worker sent an unexpected event during {event}")
        return record

    def stop(self, cgroup: Path) -> None:
        try:
            self.helper._terminate_child(self.process, cgroup)
        finally:
            self.helper._close_oracle_pipes(self.process)


def run_phase(workers: list[Worker], command: str, deadline: float,
              guard) -> list[dict]:
    for worker in workers:
        worker.send(command)
    return [worker.receive(command, deadline, guard) for worker in workers]


def wait_released(helper, cgroup: Path) -> bool:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if helper._read_uint(cgroup / "memory.swap.current") == 0:
            return True
        time.sleep(0.2)
    return False


def qualify(helper, arguments: argparse.Namespace) -> dict:
    backing = discover_backing(helper, arguments.expect)
    zswap_state = read_zswap_state(helper)
    if helper._mem_available_mib() < max(
            MIN_AVAILABLE_MIB, arguments.workload_mib + 512):
        raise helper.Blocked("host lacks MemAvailable headroom")
    try:
        kernel_log = KernelLog()
    except OSError as exc:
        raise helper.Blocked("kernel log is not readable") from exc
    decompress_before = read_decompress_failures()
    cgroup = helper._cgroup_create(
        "zswap-" + os.urandom(6).hex(), arguments.resident_mib,
        arguments.workload_mib + 128, admitted=False)
    workers: list[Worker] = []
    phases = []
    verified_pages = mismatched_pages = mismatched_bytes = 0
    released = False
    try:
        # _cgroup_create disables zswap for the older oracle. This is the one
        # qualification that needs it, bounded so eviction must happen.
        helper._write_control(cgroup / "memory.zswap.max",
                              str(arguments.zswap_mib * MIB), admitted=False)
        events_before = helper._memory_events(cgroup / "memory.events")

        def guard() -> None:
            kernel_log.poll()
            helper.require_no_cgroup_oom_events(
                events_before, helper._memory_events(cgroup / "memory.events"))
            if helper._mem_available_mib() < MIN_AVAILABLE_MIB:
                raise helper.QualificationFailure(
                    "host MemAvailable fell below the safety floor")

        for index in range(WORKERS):
            workers.append(Worker(
                helper, index, arguments.workload_mib // WORKERS, cgroup))
        for worker in workers:
            worker.receive("waiting", time.monotonic() + 30, guard)
        first = previous = snapshot(helper, cgroup, backing)
        for command in ("fill", "verify", "rewrite", "verify"):
            records = run_phase(workers, command,
                                time.monotonic() + arguments.timeout, guard)
            current = settle(helper, cgroup, backing, guard)
            phases.append({
                "phase": command,
                "seconds": max(record["seconds"] for record in records),
                **difference(current, previous)})
            print(f"phase={command} seconds={phases[-1]['seconds']} "
                  f"zswap_written_back={phases[-1]['zswap']['zswpwb']}",
                  file=sys.stderr, flush=True)
            previous = current
            if command == "verify":
                verified_pages += sum(record["pages"] for record in records)
                mismatched_pages += sum(
                    record["mismatched_pages"] for record in records)
                mismatched_bytes += sum(
                    record["mismatched_bytes"] for record in records)
        for worker in workers:
            worker.send("exit")
            if worker.process.wait(timeout=60) != 0:
                raise helper.QualificationFailure("worker exit was not clean")
        released = wait_released(helper, cgroup)
        events_after = helper._memory_events(cgroup / "memory.events")
        kernel_log.poll()
    finally:
        kernel_log.close()
        # Workers own the cgroup's only charges; stop them before removal.
        for worker in workers:
            worker.stop(cgroup)
        helper._remove_cgroup(cgroup)
    decompress_after = read_decompress_failures()
    worker_cpu_notices, unexpected = split_kernel_messages(kernel_log.lines)
    kernel_errors = False
    try:
        helper._reject_relevant_kernel_errors(unexpected)
    except helper.QualificationFailure:
        kernel_errors = True
    pages = arguments.workload_mib * MIB // PAGE_BYTES
    evidence = {
        "schema": "swapz-zswap-cooperation-v1",
        "backing": backing["kind"],
        "kernel_release": os.uname().release,
        "zswap": zswap_state,
        "limits": {"workload_mib": arguments.workload_mib,
                   "resident_mib": arguments.resident_mib,
                   "zswap_mib": arguments.zswap_mib, "workers": WORKERS},
        "phases": phases,
        "total": difference(previous, first),
        "final_failed": previous.get("swapz", {}).get("failed", 0),
        "final_error": previous.get("swapz", {}).get("error", 0),
        "expected_verified_pages": 2 * pages,
        "verified_pages": verified_pages,
        "mismatched_pages": mismatched_pages,
        "mismatched_bytes": mismatched_bytes,
        "oom_events": sum(events_after[key] - events_before[key]
                          for key in ("oom", "oom_kill")),
        "decompress_failures": (
            None if decompress_before is None or decompress_after is None
            else decompress_after - decompress_before),
        "released": released,
        "kernel_errors": kernel_errors,
        "kernel_log_complete": not kernel_log.lost,
        "worker_cpu_notices": worker_cpu_notices,
    }
    evidence["problems"] = evaluate(evidence)
    evidence["verdict"] = "FAIL" if evidence["problems"] else "PASS"
    return evidence


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect", choices=("swapz", "raw"), default="swapz")
    parser.add_argument("--workload-mib", type=int, default=192)
    parser.add_argument("--resident-mib", type=int, default=64)
    parser.add_argument("--zswap-mib", type=int, default=16)
    parser.add_argument("--timeout", type=int, default=600,
                        help="seconds allowed for each workload phase")
    parser.add_argument("--worker", metavar="SEED", help=argparse.SUPPRESS)
    parser.add_argument("--worker-mib", type=int, default=0,
                        help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    if arguments.worker is not None:
        return run_worker(arguments.worker, arguments.worker_mib)
    if not (128 <= arguments.workload_mib <= 1024 and
            arguments.workload_mib % WORKERS == 0 and
            48 <= arguments.resident_mib <= arguments.workload_mib // 2 and
            8 <= arguments.zswap_mib <= arguments.resident_mib // 2 and
            30 <= arguments.timeout <= 1800):
        print("BLOCKED: workload limits are outside the bounded range",
              file=sys.stderr)
        return 2
    if os.geteuid() != 0:
        print("BLOCKED: root is required for cgroup and mapper observation",
              file=sys.stderr)
        return 2
    helper = load_helper()
    install_interrupt_handlers()
    try:
        evidence = qualify(helper, arguments)
    except Interrupted as exc:
        print(f"ZSWAP_COOPERATION=FAIL reason=interrupted by {exc}",
              file=sys.stderr)
        return 1
    except helper.Blocked as exc:
        print(f"ZSWAP_COOPERATION=BLOCKED reason={exc}", file=sys.stderr)
        return 2
    except helper.QualificationFailure as exc:
        print(f"ZSWAP_COOPERATION=FAIL reason={exc}", file=sys.stderr)
        return 1
    print(RESULT_PREFIX + json.dumps(evidence, sort_keys=True,
                                     separators=(",", ":")))
    print(f"ZSWAP_COOPERATION={evidence['verdict']}")
    for problem in evidence["problems"]:
        print(f"  unmet: {problem}", file=sys.stderr)
    return 0 if evidence["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
