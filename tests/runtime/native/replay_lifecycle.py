"""Owned Linux rootless replay lifetime; no product/device operations.

The standalone source-contract runner serializes these invocations. All replay
children inherit the new session/group; intentionally detached sessions are not
part of this contract. Never signal a group after its leader has been reaped.
"""

import array
import ctypes
from dataclasses import dataclass
import errno
import fcntl
import os
from pathlib import Path
import secrets
import selectors
import shutil
import signal
import stat
import subprocess
import tempfile
import termios
import threading
import time


# The watchdog belongs to the caller. Cleanup has its own bounded grace, not
# another opportunity to complete replay or replace a first failure.
_CLEANUP_SECONDS = 5
_CAPTURE_BYTES = 1024 * 1024
_CAPTURE_CHUNK_BYTES = 64 * 1024
_SUPERVISOR_LOCK = threading.Lock()
_PR_SET_CHILD_SUBREAPER = 36
_PR_GET_CHILD_SUBREAPER = 37


@dataclass(frozen=True)
class ReplayOutcome:
    returncode: int | None = None
    stderr: str | bytes = ""
    failure: str | None = None
    cleanup_errors: tuple[str, ...] = ()


class OwnedReplayDirectory:
    """One mode-0700 root with pinned identity and fd-relative deletion."""

    def __init__(self, parent=None):
        if not shutil.rmtree.avoids_symlink_attacks:
            raise OSError(errno.ENOTSUP, "safe fixture cleanup unavailable")
        parent = Path(tempfile.gettempdir() if parent is None else parent).absolute()
        self.parent_fd = None
        self.root_fd = None
        self.cleaned = False
        self.cleanup_error = None
        created_identity = None
        try:
            # Create relative to the already pinned parent, not a second
            # lookup through a possibly substituted parent pathname.
            self.parent_fd = os.open(parent,
                                     os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            for _ in range(8):
                self.path = parent / ("swapz-replay-supervisor-" + secrets.token_hex(16))
                try:
                    os.mkdir(self.path.name, 0o700, dir_fd=self.parent_fd)
                    break
                except FileExistsError:
                    continue
            else:
                raise OSError(errno.EEXIST, "cannot allocate private fixture")
            created_identity = os.stat(self.path.name, dir_fd=self.parent_fd,
                                       follow_symlinks=False)
            self.root_fd = os.open(self.path.name,
                                   os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                   dir_fd=self.parent_fd)
            self.identity = os.fstat(self.root_fd)
            if not self._same_identity(created_identity, self.identity):
                raise OSError(errno.EPERM, "fixture ownership mismatch")
            if not self._matches_root():
                raise OSError(errno.EPERM, "fixture ownership mismatch")
        except BaseException:
            # Setup has not launched any writers. Remove the empty directory
            # only if its original identity is still demonstrable, even if
            # opening the root descriptor failed (e.g. descriptor exhaustion).
            if created_identity is not None:
                try:
                    current = os.stat(self.path.name, dir_fd=self.parent_fd,
                                      follow_symlinks=False)
                    if (stat.S_ISDIR(current.st_mode) and
                            current.st_uid == os.geteuid() and
                            self._same_identity(current, created_identity)):
                        os.rmdir(self.path.name, dir_fd=self.parent_fd)
                except OSError:
                    pass  # Unverified or nonempty objects must not be deleted.
            self._close_descriptors()
            raise

    @staticmethod
    def _same_identity(first, second):
        return (first.st_dev, first.st_ino) == (second.st_dev, second.st_ino)

    def _matches_root(self):
        try:
            current = os.stat(self.path.name, dir_fd=self.parent_fd,
                              follow_symlinks=False)
        except FileNotFoundError:
            return False
        return (stat.S_ISDIR(current.st_mode) and
                stat.S_IMODE(current.st_mode) == 0o700 and
                current.st_uid == os.geteuid() == self.identity.st_uid and
                self._same_identity(current, self.identity))

    def _close_descriptors(self):
        for attribute in ("root_fd", "parent_fd"):
            descriptor = getattr(self, attribute)
            if descriptor is not None:
                os.close(descriptor)
                setattr(self, attribute, None)

    def cleanup(self, *, processes_reaped=True):
        """Remove only this root, once, after its writers are gone.

        The pinned descriptor prevents traversal into a replacement pathname;
        shutil's fd-based recursion never follows a directory symlink. A root
        rename/replacement is a failure, not permission to search for it.
        """
        if self.cleaned:
            return self.cleanup_error
        self.cleaned = True
        try:
            if not processes_reaped:
                self.cleanup_error = "fixture-retained-live-process"
            elif not self._matches_root():
                self.cleanup_error = "fixture-identity-mismatch"
            else:
                # Close scandir before rmdir; all recursive walks are relative
                # to the pinned original root, never the child-supplied path.
                with os.scandir(self.root_fd) as entries:
                    for entry in entries:
                        if entry.is_dir(follow_symlinks=False):
                            shutil.rmtree(entry.name, dir_fd=self.root_fd)
                        else:
                            os.unlink(entry.name, dir_fd=self.root_fd)
                if not self._matches_root():
                    self.cleanup_error = "fixture-identity-mismatch"
                else:
                    os.rmdir(self.path.name, dir_fd=self.parent_fd)
        except OSError:
            self.cleanup_error = "fixture-cleanup-error"
        finally:
            self._close_descriptors()
        return self.cleanup_error


def _prctl(option, argument):
    # Linux subreaper adoption lets this dedicated source-contract runner reap
    # orphaned grandchildren in the owned group, even under a non-reaping PID 1.
    prctl = ctypes.CDLL(None, use_errno=True).prctl
    prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong,
                      ctypes.c_ulong, ctypes.c_ulong]
    prctl.restype = ctypes.c_int
    if prctl(option, argument, 0, 0, 0) != 0:
        error = ctypes.get_errno()
        raise OSError(error, "replay subreaper unavailable")


def _subreaper_state():
    value = ctypes.c_int()
    _prctl(_PR_GET_CHILD_SUBREAPER, ctypes.addressof(value))
    return value.value


class _ReplayCapture:
    """Drain both owned pipes without storing output on disk.

    Keep only the first stderr bytes; stdout is counted and discarded. Counts
    saturate at limit + 1 so excess output cannot grow memory or a counter.
    Only the serialized supervisor reads these descriptors.
    """

    def __init__(self):
        self.limit = _CAPTURE_BYTES
        self.counts = [0, 0]
        self.stderr = bytearray()

    @property
    def overflow(self):
        return any(count > self.limit for count in self.counts)

    def read(self, descriptor, stream_index, size):
        try:
            data = os.read(descriptor, size)
        except BlockingIOError:
            return None
        count = len(data)
        if stream_index == 1:
            remaining = self.limit - len(self.stderr)
            if remaining:
                self.stderr.extend(data[:remaining])
        self.counts[stream_index] = min(
            self.limit + 1, self.counts[stream_index] + count)
        return count

    def snapshot_pending(self, child):
        # At leader exit or watchdog expiry, capture the queued prefix before
        # killing the group. Never wait for EOF: inherited writers may still
        # be alive. Snapshot each pipe's available bytes once and read at most
        # the remaining capture/overflow budget, even during a flood.
        for stream_index, stream in enumerate((child.stdout, child.stderr)):
            descriptor = stream.fileno()
            available = array.array("i", [0])
            fcntl.ioctl(descriptor, termios.FIONREAD, available, True)
            remaining = min(available[0],
                            self.limit + 1 - self.counts[stream_index])
            while remaining > 0:
                count = self.read(descriptor, stream_index,
                                  min(_CAPTURE_CHUNK_BYTES, remaining))
                if not count:
                    break
                remaining -= count


def _wait_for_exit(child, timeout, capture):
    # WNOWAIT is essential: a reaped leader's PID may be reused before killpg.
    deadline = time.monotonic() + timeout
    with selectors.DefaultSelector() as selector:
        for stream_index, stream in enumerate((child.stdout, child.stderr)):
            descriptor = stream.fileno()
            os.set_blocking(descriptor, False)
            selector.register(descriptor, selectors.EVENT_READ, stream_index)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            result = os.waitid(os.P_PID, child.pid,
                               os.WEXITED | os.WNOHANG | os.WNOWAIT)
            if result is not None:
                return result
            # Read at most one fixed-size chunk from each ready stream per
            # iteration. A continuously ready pipe cannot starve the other
            # stream or defer the watchdog/leader check indefinitely.
            for key, _ in selector.select(min(0.02, remaining)):
                count = capture.read(key.fd, key.data, _CAPTURE_CHUNK_BYTES)
                if count == 0:
                    selector.unregister(key.fd)


def _stop_and_reap(child):
    """Signal only the still-pinned owned group; wait only owned children."""
    errors = []
    group = child.pid
    try:
        # A concurrent/unexpected reaper is a broken ownership contract.
        # Refuse to signal a numeric group if its leader is no longer ours.
        os.waitid(os.P_PID, group, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except OSError:
        return ("leader-ownership-lost",)
    try:
        os.killpg(group, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        errors.append("group-signal-error")
        # The direct child is still ours even if group signalling failed.
        try:
            child.kill()
        except OSError:
            errors.append("child-signal-error")
    try:
        child.wait(timeout=_CLEANUP_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return (*errors, "leader-reap-error")

    # After wait(), never signal the numeric group again. Subreaper adoption
    # makes descendants waitable; a negative waitpid cannot reap a peer group.
    deadline = time.monotonic() + _CLEANUP_SECONDS
    while True:
        try:
            reaped, _ = os.waitpid(-group, os.WNOHANG)
        except ChildProcessError:
            return tuple(errors)
        except OSError:
            return (*errors, "descendant-reap-error")
        if reaped:
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return (*errors, "descendant-reap-timeout")
        time.sleep(min(0.02, remaining))


def run_owned_replay(command, *, timeout, temp_parent=None):
    """Run the exact command and return a private, first-cause outcome.

    Only the dedicated, serialized source-contract caller may use this helper;
    it must not launch unrelated orphanable children while subreaping is active.
    The environment is inherited unchanged except for temporary-file ownership.
    No arbitrary child output or absolute path enters a public diagnostic.
    """
    if timeout <= 0:
        raise ValueError("positive replay watchdog required")
    with _SUPERVISOR_LOCK:
        fixture = None
        child = None
        previous_subreaper = None
        failure = None
        capture = _ReplayCapture()
        returncode = None
        cleanup_errors = []
        try:
            fixture = OwnedReplayDirectory(temp_parent)
            previous_subreaper = _subreaper_state()
            if not previous_subreaper:
                _prctl(_PR_SET_CHILD_SUBREAPER, 1)
            environment = os.environ.copy()
            for variable in ("TMPDIR", "TMP", "TEMP"):
                environment[variable] = str(fixture.path)
            # Private nonblocking pipes replace the unbounded anonymous
            # capture files. Drain both while the original watchdog runs; do
            # not close either read end or wait for EOF before group cleanup.
            try:
                child = subprocess.Popen(command, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, bufsize=0,
                                         env=environment, start_new_session=True)
            except OSError as error:
                failure = f"status=launch-error errno={error.errno}"
            else:
                observed = _wait_for_exit(child, timeout, capture)
                if observed is None:
                    failure = "status=internal-watchdog-timeout"
                else:
                    returncode = (observed.si_status if observed.si_code == os.CLD_EXITED
                                  else -observed.si_status)
                    if returncode:
                        failure = f"status=exit-error exit_status={returncode}"
                # Preserve the first bounded stderr snapshot before termination
                # can add diagnostics. Overflow fails only a successful child;
                # it must not replace a real timeout or nonzero exit.
                capture.snapshot_pending(child)
                if capture.overflow and failure is None:
                    failure = "status=child-output-limit"
        except OSError as error:
            if failure is None:
                failure = f"status=supervisor-error errno={error.errno}"
        finally:
            processes_reaped = True
            if child is not None:
                process_errors = _stop_and_reap(child)
                cleanup_errors.extend(process_errors)
                processes_reaped = not process_errors
                for stream in (child.stdout, child.stderr):
                    try:
                        stream.close()
                    except OSError:
                        cleanup_errors.append("capture-close-error")
                if returncode is None:
                    returncode = child.returncode
                elif child.returncode is not None and returncode != child.returncode:
                    cleanup_errors.append("leader-status-mismatch")
                # The actual child exit is authoritative; cleanup cannot replace
                # an earlier timeout or observed nonzero exit.
                if failure is None and returncode:
                    failure = f"status=exit-error exit_status={returncode}"
            if previous_subreaper == 0:
                try:
                    _prctl(_PR_SET_CHILD_SUBREAPER, 0)
                except OSError:
                    cleanup_errors.append("subreaper-restore-error")
            if fixture is not None:
                error = fixture.cleanup(processes_reaped=processes_reaped)
                if error:
                    cleanup_errors.append(error)
        if failure == "status=internal-watchdog-timeout":
            # Preserve the timeout parser's byte-prefix semantics, including
            # incomplete terminal records.
            stderr = bytes(capture.stderr)
        else:
            stderr = capture.stderr.decode("utf-8", errors="replace").replace(
                "\r\n", "\n").replace("\r", "\n")
        return ReplayOutcome(returncode, stderr, failure, tuple(cleanup_errors))
