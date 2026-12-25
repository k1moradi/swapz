#!/usr/bin/env python3
"""Rootless ID36 cleanup ownership tests; all cgroup files are synthetic."""

from pathlib import Path
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

# Only against a hang: on a busy computer a helper program can start very late.
HANG_GUARD_SECONDS = 180

ROOT = Path(__file__).resolve().parents[3]
QUALIFIER = ROOT / "tests/tools/qualify-resource-pressure.sh"


def shell_function(name: str) -> str:
    """Extract a top-level shell function without running the privileged script."""
    source = QUALIFIER.read_text(encoding="utf-8")
    beginning = re.search(rf"^{re.escape(name)}\(\) \{{\n", source, re.MULTILINE)
    if beginning is None:
        raise AssertionError(f"missing production helper: {name}")

    # Production helpers embed Python here-docs, whose dictionary braces can
    # look like a shell function terminator. Skip each complete here-doc before
    # accepting the function's standalone closing brace.
    here_doc = re.compile(r"<<(?P<strip>-)?\s*(?P<quote>['\"]?)(?P<word>[A-Za-z_][A-Za-z0-9_]*)(?P=quote)")
    offset = beginning.end()
    delimiter = None
    strip_tabs = False
    for line in source[beginning.end():].splitlines(keepends=True):
        if delimiter is not None:
            candidate = line.lstrip("\t") if strip_tabs else line
            if candidate.rstrip("\r\n") == delimiter:
                delimiter = None
                strip_tabs = False
            offset += len(line)
            continue
        if re.fullmatch(r"\}\r?\n?", line):
            return source[beginning.start():offset + len(line)]
        match = here_doc.search(line)
        if match is not None:
            delimiter = match.group("word")
            strip_tabs = match.group("strip") is not None
        offset += len(line)
    raise AssertionError(f"unterminated production helper: {name}")


class CleanupOwnershipFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.functions = "\n".join(shell_function(name) for name in (
            "read_owned_directory_identity", "read_open_directory_identity",
            "direct_owned_child_running", "capture_direct_child_identity",
            "signal_direct_owned_child", "signal_owned_child_if_running",
            "stop_direct_owned_child", "nested_pair_identity_action",
            "nested_pair_identity_status_category",
            "capture_nested_child_identity", "wait_nested_child_stopped",
            "signal_nested_owned_child", "classify_cleanup_cgroup_membership",
            "classify_cleanup_session_entries", "report_cleanup_refusal",
            "cleanup"))
        cls.source = QUALIFIER.read_text(encoding="utf-8")

    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="swapz-id36-cleanup-rootless-")
        self.addCleanup(self.workspace.cleanup)
        self.root = Path(self.workspace.name)
        self.cgroup = self.root / "cgroup"
        self.cgroup.mkdir()
        self.membership = self.cgroup / "cgroup.procs"
        self.membership.write_text("", encoding="ascii")
        self.cgroup_kill = self.cgroup / "cgroup.kill"
        self.cgroup_kill.write_text("untouched\n", encoding="ascii")
        self.session = self.root / "private-session"
        self.session.mkdir()

    def execute(self, body: str = "", *, status: int = 0,
                retain: bool = False, preamble: str = "",
                via_exit_trap: bool = False) -> subprocess.CompletedProcess[str]:
        # Separate synthetic invocations share one fixture only within a test;
        # discard the previous invocation's owned stop marker first.
        stop_path = self.session / "pressure.stop"
        if stop_path.is_file() and not stop_path.is_symlink():
            stop_path.unlink()

        # This stub models the kernel's refusal to remove an occupied cgroup;
        # ordinary directories contain fake control files, unlike kernfs.
        rmdir_stub = '''
rmdir() {
    if [[ $1 == "$CGROUP" ]]; then
        if [[ -f $CGROUP/cgroup.procs && ! -s $CGROUP/cgroup.procs ]]; then
            command rm -f -- "$CGROUP/cgroup.procs" "$CGROUP/cgroup.kill"
            command rmdir -- "$CGROUP"
        else
            return 1
        fi
    else
        command rmdir "$@"
    fi
}
'''
        if via_exit_trap:
            trap_beginning = self.source.index(
                "trap 'CLEANUP_ENTRY_STATUS=$? CLEANUP_ACTIVE=1; cleanup")
            trap_end = self.source.index(
                "\n\nif ! pidfd_signal_supported", trap_beginning)
            cleanup_invocation = (
                self.source[trap_beginning:trap_end] + f"\nexit {status}\n")
        else:
            cleanup_invocation = (
                (f'(exit {status})\n' if status else 'true\n') + 'cleanup\n')

        script = (
            'set -Eeuo pipefail\n'
            'CGROUP=$1\nSESSION=$2\n'
            'READY=$2/pressure.ready\nPRESSURE_ACTIVATE=$2/pressure.activate\n'
            'PRESSURE_ACTIVE=$2/pressure.active\nSTOP=$2/pressure.stop\n'
            'PAIR_READY=$2/pair.ready\nPAIR_GO=$2/pair.go\n'
            'PRESSURE_LOG=$2/pressure.log\nPAIR_LOG=$2/pair.log\n'
            'PAIR_PID=""\nPRESSURE_PID=""\n'
            'PAIR_PROCESS_IDENTITY=""\nPRESSURE_PROCESS_IDENTITY=""\n'
            'PAIR_CGROUP_PROCESS_PID=""\nPAIR_CGROUP_PROCESS_IDENTITY=""\n'
            'PAIR_RESUME_UNCERTAIN=0\n'
            'CLEANUP_ACTIVE=0\nCLEANUP_PENDING_SIGNAL_STATUS=0\n'
            'CLEANUP_ENTRY_STATUS=0\n'
            'SESSION_DIRECTORY_FD=""\nCGROUP_DIRECTORY_FD=""\n'
            'pair_cgroup_pid="123"\nCGROUP_WAS_CREATED=1\n'
            f'RETAIN_CGROUP_AND_SESSION_FOR_INVESTIGATION={int(retain)}\n'
            'PASS_EVIDENCE="ROOTLESS_FIXTURE_ID36_CLEANUP=synthetic-pass"\n'
            + self.functions + '\n'
            + 'exec {SESSION_DIRECTORY_FD}<"$SESSION"\n'
            + 'exec {CGROUP_DIRECTORY_FD}<"$CGROUP"\n'
            + 'SESSION_IDENTITY="$(read_owned_directory_identity "$SESSION")"\n'
            + 'CGROUP_IDENTITY="$(read_owned_directory_identity "$CGROUP")"\n'
            + rmdir_stub + preamble + '\n'
            + body + '\nset +e\n'
            + cleanup_invocation
        )
        return subprocess.run(
            ["bash", "-c", script, "rootless-fixture", str(self.cgroup), str(self.session)],
            capture_output=True, text=True, timeout=HANG_GUARD_SECONDS, check=False,
        )

    def assert_retained(self, result: subprocess.CompletedProcess[str],
                        category: str, *, expected_status: int = 2):
        self.assertEqual(result.returncode, expected_status, result.stderr)
        self.assertIn(f"observed:{category}", result.stderr)
        self.assertIn(f"original_exit:{0 if expected_status == 2 else expected_status}",
                      result.stderr)
        self.assertIn("retained_cleanup:", result.stderr)
        self.assertTrue(self.cgroup.exists())
        self.assertTrue(self.session.exists())
        self.assertEqual(self.cgroup_kill.read_text(encoding="ascii"), "untouched\n")
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)
        self.assertNotIn(str(self.root), result.stderr)
        self.assertNotIn(" 123", result.stderr)


    @staticmethod
    def stopped_nested_pair_preamble() -> str:
        # The cleanup coordinator owns an outer timeout; the readiness shell
        # is that timeout's child, not a direct child of the coordinator.
        return r'''
timeout --signal=TERM --kill-after=1s 8s bash -c '
    printf "pid=%s\n" "$$" > "$1"
    kill -STOP "$$"
    [[ -f $2 ]] && printf "resumed\n" > "$3"
' _ "$PAIR_READY" "$STOP" "$SESSION/../nested-resumed" \
    </dev/null >/dev/null 2>&1 &
PAIR_PID=$!
PAIR_PROCESS_IDENTITY="$(capture_direct_child_identity "$PAIR_PID")" || exit 41
for _ in {1..100}; do
    [[ -s $PAIR_READY ]] && break
    direct_owned_child_running "$PAIR_PID" || exit 42
    sleep 0.01
done
[[ -s $PAIR_READY ]] || exit 43
PAIR_CGROUP_PROCESS_PID="$(awk -F= '$1 == "pid" && NF == 2 { print $2 }' "$PAIR_READY")"
PAIR_CGROUP_PROCESS_IDENTITY="$(capture_nested_child_identity \
    "$PAIR_CGROUP_PROCESS_PID" "$PAIR_PID" "$PAIR_PROCESS_IDENTITY")" || exit 44
wait_nested_child_stopped "$PAIR_CGROUP_PROCESS_PID" "$PAIR_PID" \
    "$PAIR_PROCESS_IDENTITY" "$PAIR_CGROUP_PROCESS_IDENTITY" || exit 45
# Keep the verified stopped-state proof across the bounded outer timeout;
# process disappearance after cleanup is not proof that SIGCONT was sent.
printf '%s\n' verified-stopped > "$SESSION/../nested-stopped"
'''

    def test_nested_resume_old_string_guard_reproduction_and_numeric_contract(self):
        # The former Bash [[ ! "$numeric" ]] truth test skipped *both* 0 and 1.
        old_guard = r'''
PAIR_PID=100 PAIR_CGROUP_PROCESS_PID=101 PAIR_CGROUP_PROCESS_IDENTITY=102
for PAIR_RESUME_UNCERTAIN in 0 1; do
    if [[ -n $PAIR_PID && -n $PAIR_CGROUP_PROCESS_PID &&
          -n $PAIR_CGROUP_PROCESS_IDENTITY && ! $PAIR_RESUME_UNCERTAIN ]]; then
        printf 'old:%s:attempted\n' "$PAIR_RESUME_UNCERTAIN"
    else
        printf 'old:%s:skipped\n' "$PAIR_RESUME_UNCERTAIN"
    fi
    if [[ -n $PAIR_PID && -n $PAIR_CGROUP_PROCESS_PID &&
          -n $PAIR_CGROUP_PROCESS_IDENTITY ]] && (( PAIR_RESUME_UNCERTAIN == 0 )); then
        printf 'fixed:%s:attempted\n' "$PAIR_RESUME_UNCERTAIN"
    else
        printf 'fixed:%s:skipped\n' "$PAIR_RESUME_UNCERTAIN"
    fi
done
'''
        result = self.run_simple_shell(old_guard)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "old:0:skipped", "fixed:0:attempted",
            "old:1:skipped", "fixed:1:skipped",
        ])
        cleanup = shell_function("cleanup")
        self.assertNotIn("! $PAIR_RESUME_UNCERTAIN", cleanup)
        self.assertIn("&& (( PAIR_RESUME_UNCERTAIN == 0 )); then", cleanup)


    @unittest.skipIf(os.geteuid() == 0, "rootless reparent probe only")
    def test_reparented_readiness_child_is_not_misclassified_as_exited(self):
        # Rootless real process tree: a direct child launches a pipe-held
        # grandchild, records its PID, then exits. The grandchild stays live
        # but no longer has the recorded timeout as its parent. EOF releases
        # it cooperatively; neither the fixture nor cleanup signals an orphan.
        with tempfile.TemporaryDirectory(
                prefix="swapz-id36-reparent-", dir=self.root) as directory:
            directory_path = Path(directory)
            child_pid_path = directory_path / "child.pid"
            release_parent = directory_path / "release-parent"
            launcher = r"""
import os
from pathlib import Path
import subprocess
import sys
import time

child = subprocess.Popen(
    [sys.executable, "-I", "-c", "import sys; sys.stdin.buffer.read(1)"],
    stdin=sys.stdin, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
pid_record = Path(sys.argv[1])
pending_pid_record = pid_record.with_name(pid_record.name + ".pending")
pending_pid_record.write_text(str(child.pid), encoding="ascii")
os.replace(pending_pid_record, pid_record)
while not Path(sys.argv[2]).exists():
    time.sleep(0.01)
os._exit(0)
"""
            parent = subprocess.Popen(
                [sys.executable, "-I", "-c", launcher,
                 str(child_pid_path), str(release_parent)],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            try:
                nested_pid_text = ""
                for _ in range(300):
                    try:
                        nested_pid_text = child_pid_path.read_text(encoding="ascii")
                    except FileNotFoundError:
                        nested_pid_text = ""
                    if nested_pid_text.isdecimal() and int(nested_pid_text) > 0:
                        break
                    self.assertIsNone(parent.poll(), "launcher exited early")
                    time.sleep(0.01)
                self.assertTrue(
                    nested_pid_text.isdecimal() and int(nested_pid_text) > 0,
                    "launcher did not atomically publish a valid child PID")
                nested_pid = int(nested_pid_text)
                parent_stat = Path(f"/proc/{parent.pid}/stat").read_text(
                    encoding="ascii")
                parent_start = parent_stat[parent_stat.rfind(") ") + 2:].split()[19]
                nested_stat = Path(f"/proc/{nested_pid}/stat").read_text(
                    encoding="ascii")
                nested_start = nested_stat[nested_stat.rfind(") ") + 2:].split()[19]
                self.assertEqual(
                    int(nested_stat[nested_stat.rfind(") ") + 2:].split()[1]),
                    parent.pid)

                # Capture must succeed while the exact timeout still owns it.
                action = shell_function("nested_pair_identity_action")
                before = self.run_simple_shell(
                    action + "\nnested_pair_identity_action capture "
                    '"$1" "$2" "$3"\n',
                    Path(str(nested_pid)), Path(str(parent.pid)),
                    Path(parent_start))
                self.assertEqual(before.returncode, 0, before.stderr)
                self.assertEqual(before.stdout.strip(), nested_start)
                self.assertIn("pidfd_exited(parent_fd)", action)
                self.assertIn("pidfd_exited(child_fd)", action)

                changed_parent = self.run_simple_shell(
                    action + "\nnested_pair_identity_action capture "
                    '"$1" "$2" "$3" "$4"\n',
                    Path(str(nested_pid)), Path(str(parent.pid)),
                    Path(str(int(parent_start) + 1)), Path(nested_start))
                self.assertEqual(changed_parent.returncode, 6,
                                 changed_parent.stderr)
                changed_child = self.run_simple_shell(
                    action + "\nnested_pair_identity_action capture "
                    '"$1" "$2" "$3" "$4"\n',
                    Path(str(nested_pid)), Path(str(parent.pid)),
                    Path(parent_start), Path(str(int(nested_start) + 1)))
                self.assertEqual(changed_child.returncode, 8,
                                 changed_child.stderr)

                # Deterministically lose only the recorded timeout's stat
                # AFTER both pidfds open. The old common FileNotFoundError
                # handler misreported this live reparent-capable child as
                # status 3 (exited); status 4 must block ownership instead.
                parent_stat_read = '    raw = Path(f"/proc/{pid}/stat").read_bytes()'
                self.assertEqual(action.count(parent_stat_read), 1)
                missing_parent_stat = action.replace(
                    parent_stat_read,
                    '    if pid == parent_pid:\n'
                    '        raise FileNotFoundError("injected timeout parent loss")\n'
                    + parent_stat_read)
                parent_lost = self.run_simple_shell(
                    missing_parent_stat +
                    '\nnested_pair_identity_action capture "$1" "$2" "$3" "$4"\n',
                    Path(str(nested_pid)), Path(str(parent.pid)),
                    Path(parent_start), Path(nested_start))
                self.assertEqual(parent_lost.returncode, 4, parent_lost.stderr)

                release_parent.touch()
                self.assertEqual(parent.wait(timeout=HANG_GUARD_SECONDS), 0)
                nested_stat = Path(f"/proc/{nested_pid}/stat").read_text(
                    encoding="ascii")
                self.assertNotEqual(
                    int(nested_stat[nested_stat.rfind(") ") + 2:].split()[1]),
                    parent.pid, "controlled child must actually be reparented")

                # The former parser returned 3 (child gone) when it was the
                # *parent* that disappeared; status 4 must quarantine instead.
                after = self.run_simple_shell(
                    action + "\nnested_pair_identity_action capture "
                    '"$1" "$2" "$3" "$4"\n',
                    Path(str(nested_pid)), Path(str(parent.pid)),
                    Path(parent_start), Path(nested_start))
                self.assertEqual(after.returncode, 4, after.stderr)

                preamble = (
                    f"PAIR_PID={parent.pid}\n"
                    f"PAIR_PROCESS_IDENTITY={parent_start}\n"
                    f"PAIR_CGROUP_PROCESS_PID={nested_pid}\n"
                    f"PAIR_CGROUP_PROCESS_IDENTITY={nested_start}\n"
                    'stop_direct_owned_child() { : > "$SESSION/../unexpected-parent-stop"; return 0; }\n'
                )
                for original_status, expected_status, severity in (
                        (0, 2, "BLOCKED:"), (143, 143, "FAIL:")):
                    result = self.execute(
                        preamble=preamble, status=original_status)
                    self.assertEqual(
                        result.returncode, expected_status, result.stderr)
                    self.assertEqual(
                        result.stderr.count("phase:"), 1, result.stderr)
                    self.assertTrue(result.stderr.startswith(severity),
                                    result.stderr)
                    self.assertIn("phase:pair-resume", result.stderr)
                    self.assertRegex(
                        result.stderr,
                        r"observed:attempted-barrier-timeout-parent-"
                        r"(gone|start-changed)")
                    self.assertIn(
                        f"original_exit:{original_status}", result.stderr)
                    self.assertIn("nested_resume:attempted", result.stderr)
                    self.assertIn(
                        "retained_cleanup:child-cgroup-and-private-session",
                        result.stderr)
                    self.assertTrue(self.cgroup.exists())
                    self.assertTrue(self.session.exists())
                    self.assertFalse(
                        (self.root / "unexpected-parent-stop").exists())
                    self.assertEqual(
                        self.cgroup_kill.read_text(encoding="ascii"),
                        "untouched\n")
                    self.assertNotIn(
                        "PASS_ID36_RESOURCE_PRESSURE=", result.stdout)
            finally:
                # The only grandchild release is EOF on the original pipe;
                # never signal a reparented numeric PID, even for test cleanup.
                release_parent.touch()
                if parent.stdin is not None:
                    parent.stdin.close()
                if parent.poll() is None:
                    parent.terminate()  # exact owned Popen, not guessed PID
                parent.wait(timeout=HANG_GUARD_SECONDS)

    def test_zero_cgroup_swap_charge_guard_rejects_false_swap_evidence(self):
        guard = shell_function("require_zero_id36_cgroup_swap_charge")
        self.assertIn("memory.swap.max memory.swap.current", self.source)
        for maximum, charge, status, category in (
                ("0", "0", 0, ""),
                ("0", "4096", 1, "nonzero-charge"),
                ("max", "0", 2, "not-zero"),
                ("0", "00", 2, "invalid"),
                ("0", "-1", 2, "invalid"),
                ("0", "18446744073709551616", 2, "invalid"),
                ("0", None, 2, "unreadable"),
                (None, "0", 2, "unreadable")):
            with self.subTest(maximum=maximum, charge=charge):
                for name, value in (("memory.swap.max", maximum),
                                    ("memory.swap.current", charge)):
                    file_path = self.cgroup / name
                    file_path.unlink(missing_ok=True)
                    if value is not None:
                        file_path.write_text(value + "\n", encoding="ascii")
                result = self.run_simple_shell(
                    'CGROUP=$1\n' + guard +
                    '\nrequire_zero_id36_cgroup_swap_charge preflight\n',
                    self.cgroup)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)
                if status:
                    self.assertIn(f"observed:{category}", result.stderr)
                    self.assertIn("phase:preflight", result.stderr)
                    self.assertIn(f"original_exit:{status}", result.stderr)
                    self.assertIn("cleanup:deferred-to-owned-EXIT", result.stderr)
                else:
                    self.assertEqual(result.stderr, "")

    def test_verified_stopped_nested_child_receives_pidfd_sigcont_and_cleans(self):
        # Instrument only the wrapper's result; the actual pidfd identity and
        # signaling action, the complete cleanup and bounded owner stop are real.
        preamble = self.stopped_nested_pair_preamble() + r'''
signal_nested_owned_child() {
    nested_pair_identity_action signal "$@"
    signal_status=$?
    printf '%s\n' "$signal_status" > "$SESSION/../nested-sigcont-status"
    if (( signal_status == 0 )); then
        for _ in {1..50}; do
            [[ -f $SESSION/../nested-resumed ]] && break
            sleep 0.01
        done
    fi
    return "$signal_status"
}
'''
        result = self.execute(preamble=preamble)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(
            (self.root / "nested-sigcont-status").read_text(encoding="ascii"), "0\n")
        self.assertEqual((self.root / "nested-resumed").read_text(
            encoding="ascii"), "resumed\n")
        self.assertEqual(result.stdout, "ROOTLESS_FIXTURE_ID36_CLEANUP=synthetic-pass\n")
        self.assertFalse(self.cgroup.exists())
        self.assertFalse(self.session.exists())

    def test_uncertain_stopped_nested_child_is_quarantined_without_signal(self):
        foreign = subprocess.Popen(["sleep", "30"], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: self.stop_foreign(foreign))
        self.membership.write_text(f"{foreign.pid}\n", encoding="ascii")
        preamble = self.stopped_nested_pair_preamble() + r'''
PAIR_RESUME_UNCERTAIN=1
signal_nested_owned_child() {
    : > "$SESSION/../unexpected-nested-signal"
    return 0
}
stop_direct_owned_child() {
    : > "$SESSION/../unexpected-outer-stop"
    return 0
}
'''
        result = self.execute(preamble=preamble, status=143, retain=True)
        self.assertEqual(result.returncode, 143, result.stderr)
        self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
        self.assertIn("nested_resume:skipped-uncertain", result.stderr)
        self.assertIn("original_exit:143", result.stderr)
        self.assertIn("retained_cleanup:child-cgroup-and-private-session",
                      result.stderr)
        self.assertTrue(self.cgroup.exists())
        self.assertTrue(self.session.exists())
        self.assertFalse((self.root / "unexpected-nested-signal").exists())
        self.assertFalse((self.root / "unexpected-outer-stop").exists())
        self.assertIsNone(foreign.poll(), "foreign member must not be terminated")
        self.assertEqual(self.cgroup_kill.read_text(encoding="ascii"), "untouched\n")
        self.assertEqual((self.root / "nested-stopped").read_text(
            encoding="ascii"), "verified-stopped\n")
        # The outer timeout may reap its child after the fixture exits.
        # The verified stop and absent SIGCONT markers are the stable proof.
        self.assertFalse((self.root / "nested-resumed").exists())
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    def test_nested_resume_uncertainty_without_prior_retention_is_diagnostic(self):
        preamble = r'''
PAIR_PID=111
PAIR_PROCESS_IDENTITY=222
PAIR_CGROUP_PROCESS_PID=333
PAIR_CGROUP_PROCESS_IDENTITY=444
PAIR_RESUME_UNCERTAIN=1
wait_nested_child_stopped() { : > "$SESSION/../unexpected-wait"; return 0; }
signal_nested_owned_child() { : > "$SESSION/../unexpected-signal"; return 0; }
stop_direct_owned_child() { : > "$SESSION/../unexpected-stop"; return 0; }
'''
        result = self.execute(preamble=preamble)
        self.assert_retained(result, "skipped-uncertain")
        self.assertIn("nested_resume:skipped-uncertain", result.stderr)
        self.assertIn(
            "next_step:read-only-review-retained-state-before-retry",
            result.stderr)
        self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
        for name in ("unexpected-wait", "unexpected-signal", "unexpected-stop"):
            self.assertFalse((self.root / name).exists())

    def test_nested_resume_failed_wait_or_signal_keeps_first_exit(self):
        # Faults are injected into the exact production cleanup entry points;
        # no PID or cgroup is touched by these failure-path stubs.
        for failure, original_status, expected_observation in (
                ("wait", 143,
                 "attempted-barrier-telemetry-unavailable-or-malformed"),
                ("signal", 1,
                 "attempted-pidfd-telemetry-unavailable-or-malformed")):
            with self.subTest(failure=failure):
                preamble = r'''
PAIR_PID=111
PAIR_PROCESS_IDENTITY=222
PAIR_CGROUP_PROCESS_PID=333
PAIR_CGROUP_PROCESS_IDENTITY=444
stop_direct_owned_child() { : > "$SESSION/../unexpected-stop"; return 0; }
wait_nested_child_stopped() { : > "$SESSION/../wait-called"; return 0; }
signal_nested_owned_child() { : > "$SESSION/../signal-called"; return 0; }
'''
                if failure == "wait":
                    preamble += 'wait_nested_child_stopped() { : > "$SESSION/../wait-called"; return 2; }\n'
                else:
                    preamble += 'signal_nested_owned_child() { : > "$SESSION/../signal-called"; return 2; }\n'
                result = self.execute(preamble=preamble, status=original_status)
                self.assertEqual(result.returncode, original_status, result.stderr)
                self.assertIn("phase:pair-resume", result.stderr)
                self.assertIn(f"observed:{expected_observation}", result.stderr)
                self.assertIn(f"original_exit:{original_status}", result.stderr)
                self.assertIn("nested_resume:attempted", result.stderr)
                self.assertIn(
                    "next_step:read-only-review-retained-state-before-retry",
                    result.stderr)
                self.assertIn("retained_cleanup:child-cgroup-and-private-session",
                              result.stderr)
                self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
                self.assertTrue((self.root / "wait-called").exists())
                self.assertEqual((self.root / "signal-called").exists(),
                                 failure == "signal")
                self.assertFalse((self.root / "unexpected-stop").exists())
                self.assertTrue(self.cgroup.exists())
                self.assertTrue(self.session.exists())
                self.assertEqual(self.cgroup_kill.read_text(encoding="ascii"),
                                 "untouched\n")
                (self.root / "wait-called").unlink()
                if (self.root / "signal-called").exists():
                    (self.root / "signal-called").unlink()

    def test_prior_retention_keeps_one_nested_resume_cleanup_diagnostic(self):
        # An earlier admission/ownership refusal owns the cleanup diagnostic.
        # A later wait/SIGCONT failure must retain resources and original exit
        # without adding a second pair-resume phase.
        for failure in ("wait", "signal"):
            with self.subTest(failure=failure):
                preamble = r'''
PAIR_PID=111
PAIR_PROCESS_IDENTITY=222
PAIR_CGROUP_PROCESS_PID=333
PAIR_CGROUP_PROCESS_IDENTITY=444
stop_direct_owned_child() { : > "$SESSION/../unexpected-stop"; return 0; }
wait_nested_child_stopped() { : > "$SESSION/../wait-called"; return 0; }
signal_nested_owned_child() { : > "$SESSION/../signal-called"; return 0; }
'''
                if failure == "wait":
                    preamble += 'wait_nested_child_stopped() { : > "$SESSION/../wait-called"; return 2; }\n'
                else:
                    preamble += 'signal_nested_owned_child() { : > "$SESSION/../signal-called"; return 2; }\n'
                result = self.execute(
                    preamble=preamble, status=143, retain=True)
                self.assertEqual(result.returncode, 143, result.stderr)
                self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
                self.assertIn("phase:prior-admission", result.stderr)
                self.assertIn("nested_resume:attempted", result.stderr)
                self.assertNotIn("phase:pair-resume", result.stderr)
                self.assertIn("original_exit:143", result.stderr)
                self.assertTrue((self.root / "wait-called").exists())
                self.assertEqual((self.root / "signal-called").exists(),
                                 failure == "signal")
                self.assertFalse((self.root / "unexpected-stop").exists())
                self.assertTrue(self.cgroup.exists())
                self.assertTrue(self.session.exists())
                self.assertEqual(self.cgroup_kill.read_text(encoding="ascii"),
                                 "untouched\n")
                (self.root / "wait-called").unlink()
                if (self.root / "signal-called").exists():
                    (self.root / "signal-called").unlink()

    def test_first_cleanup_refusal_suppresses_later_nested_resume_diagnostic(self):
        # A session-identity refusal can happen before nested-child cleanup.
        # The nested wait still runs to avoid changing cleanup authority, but
        # its later failure must not overwrite the first bounded diagnostic.
        preamble = r'''
PAIR_PID=111
PAIR_PROCESS_IDENTITY=222
PAIR_CGROUP_PROCESS_PID=333
PAIR_CGROUP_PROCESS_IDENTITY=444
read_owned_directory_identity() { printf '%s\n' '0:0'; }
wait_nested_child_stopped() { : > "$SESSION/../wait-called"; return 2; }
signal_nested_owned_child() { : > "$SESSION/../unexpected-signal"; return 0; }
stop_direct_owned_child() { : > "$SESSION/../unexpected-stop"; return 0; }
'''
        result = self.execute(preamble=preamble, status=143)
        self.assertEqual(result.returncode, 143, result.stderr)
        self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
        self.assertIn("phase:session-signal", result.stderr)
        self.assertIn("observed:stale", result.stderr)
        self.assertNotIn("phase:pair-resume", result.stderr)
        self.assertIn("original_exit:143", result.stderr)
        self.assertIn("nested_resume:attempted", result.stderr)
        self.assertIn(
            "next_step:read-only-review-retained-state-before-retry",
            result.stderr)
        self.assertTrue((self.root / "wait-called").exists())
        self.assertFalse((self.root / "unexpected-signal").exists())
        self.assertFalse((self.root / "unexpected-stop").exists())
        self.assertTrue(self.cgroup.exists())
        self.assertTrue(self.session.exists())
        self.assertEqual(self.cgroup_kill.read_text(encoding="ascii"),
                         "untouched\n")

    def test_unproved_nested_identity_rmdir_refusal_is_actionable(self):
        # A nested PID and token without its tracked timeout is not authority
        # for SIGCONT, even if the final directory removal also refuses.
        preamble = r'''
PAIR_CGROUP_PROCESS_PID=333
PAIR_CGROUP_PROCESS_IDENTITY=444
signal_nested_owned_child() { : > "$SESSION/../unexpected-nested-signal"; return 0; }
rmdir() {
    if [[ $1 == "$CGROUP" ]]; then
        return 16
    fi
    command rmdir "$@"
}
'''
        result = self.execute(preamble=preamble, status=143)
        self.assert_retained(
            result, "occupied-or-unremovable", expected_status=143)
        self.assertIn("phase:rmdir", result.stderr)
        self.assertIn(
            "required:exclusive empty canonical membership and removable cgroup",
            result.stderr)
        self.assertIn("nested_resume:prohibited-unproved", result.stderr)
        self.assertIn(
            "next_step:read-only-review-retained-state-before-retry",
            result.stderr)
        self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
        self.assertFalse((self.root / "unexpected-nested-signal").exists())

    def test_partial_nested_identity_quarantines_live_outer_owner(self):
        # Model interruption after readiness publication and after its PID is
        # copied, but before nested identity capture. Neither state authorizes
        # stopping the timeout that owns a possibly stopped readiness shell.
        for state, partial_state in (
                ("ready-published", 'printf "pid=333\\n" > "$PAIR_READY"\n'),
                ("pid-captured", "PAIR_CGROUP_PROCESS_PID=333\n")):
            with self.subTest(state=state):
                ready_path = self.session / "pair.ready"
                if ready_path.exists() or ready_path.is_symlink():
                    ready_path.unlink()
                preamble = r'''
PAIR_PID=111
PAIR_PROCESS_IDENTITY=222
PAIR_CGROUP_PROCESS_PID=""
PAIR_CGROUP_PROCESS_IDENTITY=""
''' + partial_state + r'''
wait_nested_child_stopped() { : > "$SESSION/../unexpected-wait"; return 0; }
signal_nested_owned_child() { : > "$SESSION/../unexpected-nested-signal"; return 0; }
stop_direct_owned_child() { : > "$SESSION/../unexpected-outer-stop"; return 0; }
'''
                result = self.execute(preamble=preamble, status=143)
                self.assert_retained(
                    result, "prohibited-unproved", expected_status=143)
                self.assertIn("phase:pair-resume", result.stderr)
                self.assertIn(
                    "required:tracked direct timeout with exact nested process "
                    "identity, stopped-state proof and pidfd SIGCONT authority",
                    result.stderr)
                self.assertIn("nested_resume:prohibited-unproved", result.stderr)
                self.assertIn(
                    "next_step:read-only-review-retained-state-before-retry",
                    result.stderr)
                self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
                for name in ("unexpected-wait", "unexpected-nested-signal",
                             "unexpected-outer-stop"):
                    self.assertFalse((self.root / name).exists())

    def test_production_directory_pin_commands_hide_private_paths(self):
        # Execute the exact production redirection groups. Bash's own open
        # failure must stay private, and a successful grouped exec must retain
        # the opened descriptor without leaving stderr redirected.
        for descriptor_variable, path_variable in (
                ("SESSION_DIRECTORY_FD", "SESSION"),
                ("CGROUP_DIRECTORY_FD", "CGROUP")):
            with self.subTest(descriptor_variable=descriptor_variable):
                open_command = (
                    f'{{ exec {{{descriptor_variable}}}<"${path_variable}"; }} '
                    '2>/dev/null'
                )
                self.assertIn(f"if ! {open_command}; then", self.source)
                self.assertNotIn(
                    f'if ! exec {{{descriptor_variable}}}<"${path_variable}"; then',
                    self.source)

                missing_path = self.root / f"missing-{path_variable.lower()}"
                failure_script = (
                    f"{path_variable}=$1\n"
                    f"if {open_command}; then exit 91; fi\n"
                    "printf '%s\\n' 'stderr-restored-after-failure' >&2\n"
                )
                result = self.run_simple_shell(failure_script, missing_path)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    result.stderr, "stderr-restored-after-failure\n")
                self.assertNotIn(str(missing_path), result.stderr)

                pinned_path = self.root / f"pinned-{path_variable.lower()}"
                pinned_path.mkdir()
                success_script = (
                    f"{path_variable}=$1\n"
                    f"if ! {open_command}; then exit 92; fi\n"
                    f"[[ -d /proc/self/fd/${{{descriptor_variable}}} ]]\n"
                    "printf '%s\\n' 'stderr-restored-after-success' >&2\n"
                )
                result = self.run_simple_shell(success_script, pinned_path)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    result.stderr, "stderr-restored-after-success\n")

    def test_partial_cgroup_pin_refusal_keeps_first_phase_and_original_exit(self):
        # Each post-mkdir failure has a cgroup-create cause. EXIT cleanup must
        # publish that phase once, even if the caller is interrupted by TERM.
        for observation, original_exit in (
                ("directory-fd-unavailable", 2),
                ("directory-identity-unreadable", 143),
                ("descriptor-identity-stale", 2)):
            with self.subTest(observation=observation, original_exit=original_exit):
                preamble = (
                    f"CGROUP_CREATE_REFUSAL_OBSERVATION={observation}\n"
                    "RETAIN_CGROUP_AND_SESSION_FOR_INVESTIGATION=1\n"
                )
                result = self.execute(preamble=preamble, status=original_exit)
                self.assertEqual(result.returncode, original_exit, result.stderr)
                self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
                self.assertIn("phase:cgroup-create", result.stderr)
                self.assertNotIn("phase:prior-admission", result.stderr)
                self.assertIn(f"observed:{observation}", result.stderr)
                self.assertIn(f"original_exit:{original_exit}", result.stderr)
                self.assertIn("nested_resume:not-required", result.stderr)
                self.assertIn("retained_cleanup:child-cgroup-and-private-session",
                              result.stderr)
                self.assertTrue(result.stderr.startswith(
                    "BLOCKED:" if original_exit == 2 else "FAIL:"))
                self.assertNotIn(str(self.root), result.stderr)
                self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)
                self.assertTrue(self.cgroup.exists())
                self.assertTrue(self.session.exists())
                self.assertEqual(self.cgroup_kill.read_text(encoding="ascii"),
                                 "untouched\n")
                self.assertIn(f"CGROUP_CREATE_REFUSAL_OBSERVATION={observation}",
                              self.source)

    def test_function_extractor_keeps_heredoc_dictionary_body(self):
        function = shell_function("classify_cleanup_session_entries")
        self.assertIn("allowed = {", function)
        self.assertIn("for name in names:", function)
        self.assertIn("for name in sorted(names):", function)
        self.assertIn('output_mode="${1:-category}"', function)
        self.assertIn("\nPY\n    )\"; then", function)
        self.assertTrue(function.rstrip().endswith("}"))

    def test_preexisting_nonempty_guard_would_kill_foreign_process(self):
        # Exact former predicate: nonempty cgroup.procs was treated as authority
        # to write cgroup.kill, without comparing process identities.
        self.membership.write_text("123\n456\n", encoding="ascii")
        former = subprocess.run(
            ["bash", "-c", '''
                CGROUP=$1
                if [[ -f $CGROUP/cgroup.kill &&
                      -n $(cat "$CGROUP/cgroup.procs" 2>/dev/null) ]]; then
                    printf '%s\\n' 1 > "$CGROUP/cgroup.kill"
                fi
            ''', "former-cleanup", str(self.cgroup)],
            capture_output=True, text=True, timeout=HANG_GUARD_SECONDS, check=False)
        self.assertEqual(former.returncode, 0, former.stderr)
        self.assertEqual(self.cgroup_kill.read_text(encoding="ascii"), "1\n")
        self.cgroup_kill.write_text("untouched\n", encoding="ascii")
        self.assert_retained(self.execute(), "foreign")

    def test_empty_cgroup_allows_cleanup_and_only_then_pass(self):
        result = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ROOTLESS_FIXTURE_ID36_CLEANUP=synthetic-pass\n")
        self.assertFalse(self.cgroup.exists())
        self.assertFalse(self.session.exists())
        self.assertEqual(result.stderr, "")

    def test_stale_admitted_pid_is_not_cleanup_authority(self):
        self.membership.write_text("123\n", encoding="ascii")
        self.assert_retained(self.execute(), "stale")

    def test_reaped_direct_child_pid_is_stale_cleanup_membership(self):
        # A reaped child's numeric PID is no longer termination authority,
        # even if synthetic cgroup membership still reports that PID.
        preamble = '''
sleep 0.3 >/dev/null 2>&1 &
PAIR_PID=$!
PAIR_PROCESS_IDENTITY="$(capture_direct_child_identity "$PAIR_PID")"
# Preserve the admitted readiness identity after reaping.
pair_cgroup_pid="$PAIR_PID"
wait "$PAIR_PID"
printf '%s\\n' "$PAIR_PID" > "$CGROUP/cgroup.procs"
'''
        result = self.execute(preamble=preamble)
        self.assert_retained(result, "stale")
        self.assertIn("phase:membership", result.stderr)

    def test_delayed_cgroup_departure_after_stale_snapshot_can_clean(self):
        self.membership.write_text("123\n", encoding="ascii")
        # The first observation is stale; the child departs before the next.
        # The bounded grace period never grants numeric-PID signal authority.
        preamble = '''
awk() {
    command awk "$@"
    if [[ ! -e $SESSION/pressure.active ]]; then
        : > "$SESSION/pressure.active"
        : > "$CGROUP/cgroup.procs"
    fi
}
'''
        result = self.execute(preamble=preamble)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ROOTLESS_FIXTURE_ID36_CLEANUP=synthetic-pass\n")
        self.assertEqual(result.stderr, "")
        self.assertFalse(self.cgroup.exists())
        self.assertFalse(self.session.exists())

    def test_foreign_member_entering_after_initial_admission_is_retained(self):
        # The recorded readiness PID was accepted earlier; membership changed
        # while the pressure pair ran, and cleanup must not reuse that proof.
        self.membership.write_text("123\n456\n", encoding="ascii")
        self.assert_retained(self.execute(), "foreign")

    def test_malformed_duplicate_overflow_and_unreadable_inventory(self):
        for member_content in ("123\n123\n", "123\n-1\n", "000123\n",
                               "4194305\n", "123\n" * 129, "bad\n"):
            with self.subTest(content=member_content[:20]):
                self.membership.write_text(member_content, encoding="ascii")
                self.assert_retained(self.execute(), "malformed")
        self.membership.unlink()
        self.assert_retained(self.execute(), "unreadable")
        self.membership.mkdir()
        self.assert_retained(self.execute(), "unreadable")
        self.membership.rmdir()
        self.membership.symlink_to(self.root / "missing")
        self.assert_retained(self.execute(), "unreadable")

    def test_process_arriving_between_membership_snapshots_is_never_signaled(self):
        foreign = subprocess.Popen(["sleep", "30"], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: self.stop_foreign(foreign))
        # Stop one positively identified Bash child first. Then make the live
        # foreign process appear only after the first empty membership read.
        # The signal log must contain only the owned child, never the newcomer.
        preamble = f'''
sleep 30 >/dev/null 2>&1 &
PAIR_PID=$!
PAIR_PROCESS_IDENTITY="$(capture_direct_child_identity "$PAIR_PID")"
awk() {{
    command awk "$@"
    if [[ ! -e $SESSION/snapshot-seen ]]; then
        : > "$SESSION/snapshot-seen"
        printf '%s\\n' {foreign.pid} > "$CGROUP/cgroup.procs"
    fi
}}
signal_direct_owned_child() {{
    printf '%s\\n' "$1" >> "$SESSION/pair.log"
    command kill -TERM -- "$1"
}}
'''
        result = self.execute(preamble=preamble)
        self.assert_retained(result, "foreign")
        self.assertIn("phase:pre-rmdir", result.stderr)
        self.assertIsNone(foreign.poll(), "late foreign member must survive cleanup")
        signaled_pids = (self.session / "pair.log").read_text(
            encoding="ascii").splitlines()
        self.assertEqual(len(signaled_pids), 1, result.stderr)
        self.assertNotEqual(signaled_pids[0], str(foreign.pid))
        self.assertNotIn(str(foreign.pid), result.stderr)

    def test_arrival_during_rmdir_preserves_evidence(self):
        preamble = '''
rmdir() {
    if [[ $1 == "$CGROUP" ]]; then
        printf '%s\\n' 456 > "$CGROUP/cgroup.procs"
        return 1
    fi
    command rmdir "$@"
}
'''
        result = self.execute(preamble=preamble)
        self.assert_retained(result, "occupied-or-unremovable")
        self.assertIn("phase:rmdir", result.stderr)

    def test_reappearing_cgroup_path_after_rmdir_preserves_session(self):
        preamble = '''
rmdir() {
    if [[ $1 == "$CGROUP" ]]; then
        command rm -f -- "$CGROUP/cgroup.procs" "$CGROUP/cgroup.kill"
        command rmdir -- "$CGROUP" || return 1
        command mkdir -- "$CGROUP"
        return 0
    fi
    command rmdir "$@"
}
'''
        result = self.execute(preamble=preamble)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("phase:post-rmdir", result.stderr)
        self.assertTrue(self.cgroup.exists())
        self.assertTrue(self.session.exists())
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    def test_session_replacement_after_cgroup_removal_retains_only_session(self):
        # A post-rmdir replacement cannot redirect pinned scratch ownership.
        preamble = '''
rmdir() {
    if [[ $1 == "$CGROUP" ]]; then
        command rm -f -- "$CGROUP/cgroup.procs" "$CGROUP/cgroup.kill"
        command rmdir -- "$CGROUP" || return 1
        command mv -- "$SESSION" "$SESSION.original"
        command mkdir -- "$SESSION"
        return 0
    fi
    command rmdir "$@"
}
'''
        result = self.execute(preamble=preamble)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(self.cgroup.exists())
        self.assertTrue(self.session.exists())
        self.assertTrue((self.root / "private-session.original").exists())
        self.assertIn("phase:session-identity", result.stderr)
        self.assertIn("observed:stale", result.stderr)
        self.assertIn("original_exit:0", result.stderr)
        self.assertIn("retained_cleanup:private-session", result.stderr)
        self.assertNotIn(str(self.root), result.stderr)
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    def test_cgroup_replacement_before_cleanup_is_stale(self):
        preamble = '''
command rm -f -- "$CGROUP/cgroup.procs" "$CGROUP/cgroup.kill"
command rmdir -- "$CGROUP"
command mkdir -- "$CGROUP"
: > "$CGROUP/cgroup.procs"
printf '%s\\n' untouched > "$CGROUP/cgroup.kill"
'''
        result = self.execute(preamble=preamble)
        self.assert_retained(result, "stale")
        self.assertIn("phase:cgroup-identity", result.stderr)

    def test_session_replacement_cannot_be_signaled_or_deleted(self):
        target = self.root / "foreign-target"
        target.write_text("secret\n", encoding="ascii")
        preamble = '''
command rmdir -- "$SESSION"
command mkdir -- "$SESSION"
printf '%s\\n' foreign > "$SESSION/foreign.keep"
ln -s "${SESSION%/*}/foreign-target" "$STOP"
'''
        result = self.execute(preamble=preamble)
        self.assert_retained(result, "stale")
        self.assertIn("phase:session-signal", result.stderr)
        self.assertIn("retained_cleanup:child-cgroup-and-private-session",
                      result.stderr)
        self.assertEqual(target.read_text(encoding="ascii"), "secret\n")
        self.assertEqual((self.session / "foreign.keep").read_text(encoding="ascii"),
                         "foreign\n")

    def test_existing_regular_stop_marker_is_accepted(self):
        result = self.execute(preamble=': > "$STOP"\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ROOTLESS_FIXTURE_ID36_CLEANUP=synthetic-pass\n")
        self.assertFalse(self.cgroup.exists())
        self.assertFalse(self.session.exists())

    def test_existing_stop_symlink_is_never_followed(self):
        target = self.root / "foreign-target"
        target.write_text("secret\n", encoding="ascii")
        preamble = 'ln -s "${SESSION%/*}/foreign-target" "$STOP"\n'
        result = self.execute(preamble=preamble)
        self.assert_retained(result, "stale")
        self.assertIn("phase:session-signal", result.stderr)
        self.assertEqual(target.read_text(encoding="ascii"), "secret\n")

    def test_unknown_session_entry_blocks_nonrecursive_cleanup(self):
        result = self.execute(preamble="printf '%s\\n' foreign > \"$SESSION/foreign.keep\"\n")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(self.cgroup.exists())
        self.assertTrue(self.session.exists())
        self.assertEqual((self.session / "foreign.keep").read_text(encoding="ascii"),
                         "foreign\n")
        self.assertTrue((self.session / "pressure.stop").is_file())
        self.assertIn("phase:session-inventory", result.stderr)
        self.assertIn("observed:unexpected", result.stderr)
        self.assertIn("original_exit:0", result.stderr)
        self.assertIn("retained_cleanup:private-session", result.stderr)
        self.assertNotIn("retained_cleanup:child-cgroup-and-private-session",
                         result.stderr)
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    def test_known_session_entry_arriving_after_inventory_is_retained(self):
        # The former bulk rm listed every canonical name, so this late file was
        # created after inventory and then erased by that same rm invocation.
        # Snapshot-only deletion must leave it for the final rmdir refusal.
        preamble = '''
SESSION_RM_INJECTED=0
rm() {
    if [[ $# -ge 2 && $1 == -f && $2 == -- &&
          $SESSION_RM_INJECTED == 0 ]]; then
        SESSION_RM_INJECTED=1
        printf '%s\\n' late > "$SESSION/pair.log"
    fi
    command rm "$@"
}
'''
        result = self.execute(preamble=preamble)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(self.cgroup.exists())
        self.assertTrue(self.session.exists())
        self.assertEqual((self.session / "pair.log").read_text(encoding="ascii"),
                         "late\n")
        self.assertIn("phase:session-remove", result.stderr)
        self.assertIn("observed:occupied-or-unremovable", result.stderr)
        self.assertIn("original_exit:0", result.stderr)
        self.assertIn("retained_cleanup:private-session", result.stderr)
        self.assertNotIn(str(self.root), result.stderr)
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    def test_term_before_cleanup_local_traps_is_latched(self):
        # Exercise the production EXIT/signal trap block. DEBUG injects TERM
        # before cleanup's first local trap is installed, then removes itself.
        body = r'''
set -T
early_term_sent=0
trap 'if [[ ${FUNCNAME[0]:-} == cleanup && $early_term_sent == 0 ]]; then early_term_sent=1; trap - DEBUG; kill -TERM "$BASHPID"; fi' DEBUG
'''
        result = self.execute(body=body, via_exit_trap=True)
        self.assertEqual(result.returncode, 143, result.stderr)
        self.assertFalse(self.cgroup.exists())
        self.assertFalse(self.session.exists())
        self.assertIn("phase:cleanup-signal", result.stderr)
        self.assertIn("observed:signal-143", result.stderr)
        self.assertIn("original_exit:143", result.stderr)
        self.assertIn("cleanup_disposition:completed-owned", result.stderr)
        self.assertIn("retained_cleanup:none", result.stderr)
        self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
        self.assertNotIn(str(self.root), result.stderr)
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    def test_first_signal_survives_cleanup_trap_handoff(self):
        # HUP lands before local cleanup traps; TERM lands after they are
        # installed but before pending-state adoption. The earlier HUP wins.
        body = r'''
set -T
signal_stage=0
trap 'if [[ ${FUNCNAME[0]:-} == cleanup ]]; then if (( signal_stage == 0 )); then signal_stage=1; kill -HUP "$BASHPID"; elif (( signal_stage == 1 )) && [[ $BASH_COMMAND == "trap - EXIT" ]]; then signal_stage=2; trap - DEBUG; kill -TERM "$BASHPID"; fi; fi' DEBUG
'''
        result = self.execute(body=body, via_exit_trap=True)
        self.assertEqual(result.returncode, 129, result.stderr)
        self.assertFalse(self.cgroup.exists())
        self.assertFalse(self.session.exists())
        self.assertIn("phase:cleanup-signal", result.stderr)
        self.assertIn("observed:signal-129", result.stderr)
        self.assertIn("original_exit:129", result.stderr)
        self.assertIn("cleanup_disposition:completed-owned", result.stderr)
        self.assertIn("retained_cleanup:none", result.stderr)
        self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
        self.assertNotIn(str(self.root), result.stderr)
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    @staticmethod
    def term_during_cgroup_rmdir_preamble() -> str:
        return r'''
rmdir() {
    if [[ $1 == "$CGROUP" ]]; then
        kill -TERM "$BASHPID"
        return 1
    fi
    command rmdir "$@"
}
'''

    def test_term_during_cgroup_rmdir_preserves_existing_failure(self):
        # A secondary TERM must not replace an already failing original status.
        preamble = self.term_during_cgroup_rmdir_preamble()
        for original_status in (1, 143):
            with self.subTest(original_status=original_status):
                result = self.execute(preamble=preamble, status=original_status)
                self.assert_retained(
                    result, "occupied-or-unremovable",
                    expected_status=original_status)
                self.assertIn("phase:rmdir", result.stderr)
                self.assertNotIn("phase:cleanup-signal", result.stderr)
                self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)

    def test_term_before_cgroup_rmdir_refusal_remains_first_cleanup_error(self):
        # With no earlier failure, TERM occurs before the rmdir refusal and
        # therefore owns the single public cleanup phase.
        result = self.execute(preamble=self.term_during_cgroup_rmdir_preamble())
        self.assertEqual(result.returncode, 143, result.stderr)
        self.assertTrue(self.cgroup.exists())
        self.assertTrue(self.session.exists())
        self.assertEqual(self.cgroup_kill.read_text(encoding="ascii"), "untouched\n")
        self.assertIn("phase:cleanup-signal", result.stderr)
        self.assertNotIn("phase:rmdir", result.stderr)
        self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
        self.assertIn("ownership_proof:pinned-created-directory-identities-only",
                      result.stderr)
        self.assertIn("observed:signal-143", result.stderr)
        self.assertIn("original_exit:143", result.stderr)
        self.assertIn("resumption_action:not-required", result.stderr)
        self.assertIn(
            "cleanup_disposition:retained-child-cgroup-and-private-session",
            result.stderr)
        self.assertIn("retained_cleanup:child-cgroup-and-private-session",
                      result.stderr)
        self.assertIn("cleanup_refusal:rmdir-occupied-or-unremovable",
                      result.stderr)
        self.assertIn("next_step:read-only-review-retained-state-before-retry",
                      result.stderr)
        self.assertNotIn(str(self.root), result.stderr)
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    def test_term_during_completed_cleanup_never_reports_pass(self):
        # Signal only the synthetic coordinator, never an unproved PID.
        preamble = r'''
rmdir() {
    if [[ $1 == "$CGROUP" ]]; then
        kill -TERM "$BASHPID"
        command rm -f -- "$CGROUP/cgroup.procs" "$CGROUP/cgroup.kill"
    fi
    command rmdir "$@"
}
'''
        result = self.execute(preamble=preamble)
        self.assertEqual(result.returncode, 143, result.stderr)
        self.assertFalse(self.cgroup.exists())
        self.assertFalse(self.session.exists())
        self.assertIn("phase:cleanup-signal", result.stderr)
        self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
        self.assertIn("ownership_proof:pinned-created-directory-identities-only",
                      result.stderr)
        self.assertIn("observed:signal-143", result.stderr)
        self.assertIn("original_exit:143", result.stderr)
        self.assertIn("resumption_action:not-required", result.stderr)
        self.assertIn("cleanup_disposition:completed-owned", result.stderr)
        self.assertIn("retained_cleanup:none", result.stderr)
        self.assertIn("cleanup_refusal:none", result.stderr)
        self.assertIn("next_step:review-interruption-and-rerun-ID36-after-verifying-owned-state",
                      result.stderr)
        self.assertNotIn(str(self.root), result.stderr)
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    def test_term_before_final_session_rmdir_reports_session_only_retention(self):
        preamble = r'''
rmdir() {
    if [[ $1 == "$CGROUP" ]]; then
        if [[ -f $CGROUP/cgroup.procs && ! -s $CGROUP/cgroup.procs ]]; then
            command rm -f -- "$CGROUP/cgroup.procs" "$CGROUP/cgroup.kill"
            command rmdir -- "$CGROUP"
        else
            return 1
        fi
    elif [[ $1 == "$SESSION" ]]; then
        kill -TERM "$BASHPID"
        return 16
    else
        command rmdir "$@"
    fi
}
'''
        result = self.execute(preamble=preamble)
        self.assertEqual(result.returncode, 143, result.stderr)
        self.assertFalse(self.cgroup.exists())
        self.assertTrue(self.session.exists())
        self.assertEqual(tuple(self.session.iterdir()), ())
        self.assertIn("phase:cleanup-signal", result.stderr)
        self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
        self.assertIn("original_exit:143", result.stderr)
        self.assertIn("resumption_action:not-required", result.stderr)
        self.assertIn("cleanup_disposition:retained-private-session",
                      result.stderr)
        self.assertIn("retained_cleanup:private-session", result.stderr)
        self.assertIn(
            "cleanup_refusal:session-remove-occupied-or-unremovable",
            result.stderr)
        self.assertIn("next_step:read-only-review-retained-state-before-retry",
                      result.stderr)
        self.assertNotIn(str(self.root), result.stderr)
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    def test_final_private_session_rmdir_failure_preserves_signal_exit(self):
        # An identity-validated, emptied session can still fail its final
        # rmdir. The already removed cgroup must not be reported as retained.
        preamble = '''
rmdir() {
    if [[ $1 == "$SESSION" ]]; then
        printf x >> "$SESSION/../session-rmdir-attempts"
        return 16
    fi
    if [[ $1 == "$CGROUP" ]]; then
        if [[ -f $CGROUP/cgroup.procs && ! -s $CGROUP/cgroup.procs ]]; then
            command rm -f -- "$CGROUP/cgroup.procs" "$CGROUP/cgroup.kill"
            command rmdir -- "$CGROUP"
        else
            return 1
        fi
    else
        command rmdir "$@"
    fi
}
'''
        original_session_identity = (
            self.session.stat().st_dev, self.session.stat().st_ino)
        result = self.execute(preamble=preamble, status=143)
        self.assertEqual(result.returncode, 143, result.stderr)
        self.assertFalse(self.cgroup.exists())
        self.assertTrue(self.session.exists())
        retained_session_identity = (
            self.session.stat().st_dev, self.session.stat().st_ino)
        self.assertEqual(retained_session_identity, original_session_identity)
        self.assertEqual(tuple(self.session.iterdir()), ())
        self.assertEqual(
            (self.root / "session-rmdir-attempts").read_text(encoding="ascii"),
            "x")
        self.assertIn("FAIL: ID36 private scratch cleanup did not complete",
                      result.stderr)
        self.assertIn("phase:session-remove", result.stderr)
        self.assertIn("required:same created removable private session with only known entries",
                      result.stderr)
        self.assertIn("observed:occupied-or-unremovable", result.stderr)
        self.assertIn("original_exit:143", result.stderr)
        self.assertIn("retained_cleanup:private-session", result.stderr)
        self.assertIn("nested_resume:not-required", result.stderr)
        self.assertIn(
            "next_step:read-only-review-retained-state-before-retry",
            result.stderr)
        self.assertNotIn("retained_cleanup:child-cgroup-and-private-session",
                         result.stderr)
        self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
        self.assertNotIn(str(self.root), result.stderr)
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    def test_private_session_replacement_after_final_rmdir_is_retained(self):
        # A successful rmdir does not authorize a new session at the old path.
        # The pinned descriptor keeps the original identity distinguishable.
        preamble = '''
rmdir() {
    if [[ $1 == "$CGROUP" ]]; then
        if [[ -f $CGROUP/cgroup.procs && ! -s $CGROUP/cgroup.procs ]]; then
            command rm -f -- "$CGROUP/cgroup.procs" "$CGROUP/cgroup.kill"
            command rmdir -- "$CGROUP"
        else
            return 1
        fi
    elif [[ $1 == "$SESSION" ]]; then
        command rmdir -- "$SESSION" || return 1
        command mkdir -- "$SESSION"
    else
        command rmdir "$@"
    fi
}
'''
        original_session_identity = (
            self.session.stat().st_dev, self.session.stat().st_ino)
        result = self.execute(preamble=preamble)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(self.cgroup.exists())
        self.assertTrue(self.session.exists())
        replacement_session_identity = (
            self.session.stat().st_dev, self.session.stat().st_ino)
        self.assertNotEqual(replacement_session_identity, original_session_identity)
        self.assertEqual(tuple(self.session.iterdir()), ())
        self.assertIn("phase:session-post-rmdir", result.stderr)
        self.assertIn("observed:stale", result.stderr)
        self.assertIn("original_exit:0", result.stderr)
        self.assertIn("retained_cleanup:private-session", result.stderr)
        self.assertNotIn("retained_cleanup:child-cgroup-and-private-session",
                         result.stderr)
        self.assertEqual(result.stderr.count("phase:"), 1, result.stderr)
        self.assertNotIn(str(self.root), result.stderr)
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    def test_interrupted_session_unlink_keeps_original_failure_and_evidence(self):
        # Model an interrupted unlink after one known file was removed.
        # Earlier FAIL wins, and the remaining session is still quarantined.
        preamble = '''
: > "$SESSION/pair.log"
rm() {
    if [[ $# -ge 2 && $1 == -f && $2 == -- ]]; then
        command rm -f -- "$SESSION/pair.log"
        return 130
    fi
    command rm "$@"
}
'''
        result = self.execute(preamble=preamble, status=1)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertFalse(self.cgroup.exists())
        self.assertTrue(self.session.exists())
        self.assertFalse((self.session / "pair.log").exists())
        self.assertTrue((self.session / "pressure.stop").exists())
        self.assertIn("FAIL: ID36 private scratch cleanup did not complete",
                      result.stderr)
        self.assertIn("phase:session-remove", result.stderr)
        self.assertIn("observed:unremovable-known-entry", result.stderr)
        self.assertIn("original_exit:1", result.stderr)
        self.assertIn("retained_cleanup:private-session", result.stderr)
        self.assertNotIn(str(self.root), result.stderr)
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    def test_prior_retention_and_original_failure_precedence(self):
        self.assert_retained(self.execute(retain=True), "foreign-or-uncertain")
        self.membership.write_text("456\n", encoding="ascii")
        result = self.execute(status=1)
        self.assert_retained(result, "foreign", expected_status=1)
        self.assertIn("FAIL: ID36 cleanup ownership refused", result.stderr)
        result = self.execute(status=143)
        self.assertEqual(result.returncode, 143, result.stderr)
        self.assertIn("original_exit:143", result.stderr)
        self.assertTrue(self.session.exists())

    def test_failed_initial_cgroup_creation_never_removes_other_cgroup(self):
        result = self.execute(preamble="CGROUP_WAS_CREATED=0\n")
        self.assert_retained(result, "unowned")

    def test_missing_previously_created_cgroup_retains_session(self):
        preamble = '''
command rm -f -- "$CGROUP/cgroup.procs" "$CGROUP/cgroup.kill"
command rmdir -- "$CGROUP"
'''
        result = self.execute(preamble=preamble)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("phase:cgroup-identity", result.stderr)
        self.assertTrue(self.session.exists())
        self.assertNotIn("PASS_ID36_RESOURCE_PRESSURE=", result.stdout)

    def test_untracked_live_pid_is_not_signaled(self):
        # The 'tracked' PID is actually an unrelated child of Python, never a
        # Bash background job. A forged/stale numeric PID cannot authorize kill.
        foreign = subprocess.Popen(["sleep", "30"], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: self.stop_foreign(foreign))
        self.membership.write_text(f"{foreign.pid}\n", encoding="ascii")
        result = self.execute(preamble=f"PAIR_PID={foreign.pid}\n")
        self.assert_retained(result, "foreign")
        self.assertIsNone(foreign.poll(), "cleanup must not terminate an untracked PID")

    def test_owned_direct_child_may_be_terminated_without_foreign_kill(self):
        foreign = subprocess.Popen(["sleep", "30"], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: self.stop_foreign(foreign))
        self.membership.write_text(f"{foreign.pid}\n", encoding="ascii")
        preamble = '''
sleep 30 >/dev/null 2>&1 &
PAIR_PID=$!
PAIR_PROCESS_IDENTITY="$(capture_direct_child_identity "$PAIR_PID")"
'''
        result = self.execute(preamble=preamble)
        self.assert_retained(result, "foreign")
        self.assertIsNone(foreign.poll(), "foreign cgroup member must survive")

    def test_pinned_directory_identity_detects_same_path_replacement(self):
        helpers = (shell_function("read_owned_directory_identity") +
                   shell_function("read_open_directory_identity"))
        directory = self.root / "pinned"
        directory.mkdir()
        script = helpers + r'''
directory=$1
exec {directory_fd}<"$directory"
before="$(read_owned_directory_identity "$directory")"
pinned="$(read_open_directory_identity "$directory_fd")"
rmdir "$directory"
mkdir "$directory"
after="$(read_owned_directory_identity "$directory")"
[[ $before == "$pinned" ]]
[[ $after != "$pinned" ]]
'''
        result = self.run_simple_shell(script, directory)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_pidfd_identity_mismatch_refuses_signal(self):
        helpers = "\n".join(shell_function(name) for name in (
            "direct_owned_child_running", "capture_direct_child_identity",
            "signal_direct_owned_child"))
        script = helpers + r'''
sleep 30 >/dev/null 2>&1 &
tracked_pid=$!
identity="$(capture_direct_child_identity "$tracked_pid")"
bad_identity=$((identity + 1))
set +e
signal_direct_owned_child "$tracked_pid" "$bad_identity" 15
signal_status=$?
set -e
kill -0 "$tracked_pid"
kill -TERM "$tracked_pid"
wait "$tracked_pid" 2>/dev/null || true
printf '%s\n' "$signal_status"
'''
        result = subprocess.run(
            ["bash", "-c", "set -Eeuo pipefail\n" + script],
            capture_output=True, text=True, timeout=HANG_GUARD_SECONDS, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "3\n")

    @staticmethod
    def run_simple_shell(script: str, *arguments: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", "-c", "set -Eeuo pipefail\n" + script, "fixture",
             *map(str, arguments)],
            capture_output=True, text=True, timeout=HANG_GUARD_SECONDS, check=False,
        )

    @staticmethod
    def stop_foreign(process: subprocess.Popen):
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)

    def test_source_never_uses_ambiguous_group_or_pid_termination(self):
        executable_source = "\n".join(
            line for line in self.source.splitlines()
            if not line.lstrip().startswith("#"))
        self.assertNotIn('> "$CGROUP/cgroup.kill"', executable_source)
        self.assertNotIn('kill -TERM -- "$tracked_pid"', executable_source)
        self.assertNotIn('kill -KILL -- "$tracked_pid"', executable_source)
        self.assertNotIn('rm -rf -- "$SESSION"', executable_source)
        self.assertIn("os.pidfd_open(pid)", self.source)
        self.assertIn("signal.pidfd_send_signal(pidfd, signal_number)", self.source)
        self.assertIn('CGROUP_IDENTITY="$(read_owned_directory_identity "$CGROUP")"',
                      self.source)
        self.assertIn('SESSION_IDENTITY="$(read_owned_directory_identity "$SESSION")"',
                      self.source)
        self.assertIn('local membership_path="/proc/self/fd/$CGROUP_DIRECTORY_FD/cgroup.procs"',
                      self.source)
        cleanup = shell_function("cleanup")
        self.assertIn("local current_identity child_cleanup_status session_fd_path",
                      cleanup)
        session_path_assignment = (
            'session_fd_path="/proc/self/fd/$SESSION_DIRECTORY_FD"')
        self.assertIn(session_path_assignment, cleanup)
        self.assertLess(
            cleanup.index("if [[ -z ${SESSION_DIRECTORY_FD:-}"),
            cleanup.index(session_path_assignment))
        self.assertIn("classify_cleanup_session_entries", self.source)
        self.assertIn("classify_cleanup_session_entries snapshot", cleanup)
        self.assertIn('rm -f -- "$session_fd_path/$session_entry"', cleanup)
        self.assertNotIn('rm -f -- "$session_fd_path/pressure.ready"', cleanup)
        self.assertIn("read_open_directory_identity", self.source)
        self.assertIn("report_cleanup_refusal", self.source)


if __name__ == "__main__":
    unittest.main()
