#!/usr/bin/env python3
"""Hermetic rootless swapz package transaction and provenance tests."""
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

# Only against a hang: on a busy computer a helper program can start very late.
HANG_GUARD_SECONDS = 180

ROOT = Path(__file__).resolve().parents[3]
# The fixture copies its own repository, so its location is arbitrary. The
# system temporary directory is RAM-backed on ordinary hosts; on a USB-root
# checkout the installer's many fsyncs otherwise take minutes under load and
# expire bounded crash checkpoints. Crash injection here is SIGKILL and
# injected I/O errors, never power loss, so storage type changes no assertion.
BASE = Path(tempfile.gettempdir())
VERSION = (ROOT / "src/kernel/VERSION").read_text().strip()
SCRIPT = ROOT / "packaging/package-dkms.sh"
SOURCE_SHA = "0123456789abcdef0123456789abcdef01234567"
STAGES = (
    "Build module and helpers",
    "Native and rootless contracts",
    "Kernel warnings W=1",
    "Kernel warnings W=2",
    "Owned RAM smoke + mixed/QD pilot",
)
# Upgrade publication can exceed the old 8-second test deadline on this host.
# Keep crash-injection waits bounded while allowing durable filesystem work to finish.
DURABLE_CHECKPOINT_TIMEOUT_SECONDS = 60
# Two different uncompressed packaging fixtures exceeded 15 seconds on
# independent slower hosts during exact-source qualification. Bound ordinary
# durable transactions to 60 seconds without relaxing negative checks or the
# explicit short watchdogs used by fault-injection tests.
# Process-group reaping after a watchdog kill remains independently bounded.
PACKAGE_TRANSACTION_TIMEOUT_SECONDS = 180
COMPRESSED_DKMS_TRANSACTION_TIMEOUT_SECONDS = 180
PACKAGE_PROCESS_GROUP_REAP_TIMEOUT_SECONDS = 180
COMPRESSED_DKMS_SUFFIXES = frozenset((".zst", ".xz", ".gz"))


def package_codec_variant(environment):
    """Return a bounded codec label suitable for failure diagnostics."""
    raw_variants = tuple(
        environment.get(name, "")
        for name in (
            "SWAPZ_FAKE_DKMS_MODULE_SUFFIX",
            "SWAPZ_FAKE_DKMS_EXTRA_MODULE_SUFFIX",
            "SWAPZ_FAKE_REMOVE_RETAIN_SUFFIX",
        )
        if environment.get(name, "")
    )
    known_variants = {
        variant for variant in raw_variants
        if variant in COMPRESSED_DKMS_SUFFIXES
    }
    if len(known_variants) == 1:
        return next(iter(known_variants))
    if len(known_variants) > 1:
        return "mixed"
    return "unknown" if raw_variants else "uncompressed"


class PackageInvocationTimeout(subprocess.TimeoutExpired):
    """Report an expired test watchdog without exposing sandbox paths."""

    def __init__(
            self, action, codec_variant, budget, budget_reason, elapsed,
            disposition, original_exit_status):
        super().__init__(["bash", "package-dkms.sh", action], budget)
        self.action = action
        self.codec_variant = codec_variant
        self.budget_reason = budget_reason
        self.elapsed = elapsed
        self.disposition = disposition
        self.original_exit_status = original_exit_status

    def __str__(self):
        if self.original_exit_status is None:
            first_cause = "fixture_watchdog_expired"
            original_exit_status = "still_running"
            fixture_phase = "command_watchdog"
        else:
            # A descendant can keep output pipes open after the package exits.
            # Never replace that original exit status with the pipe watchdog.
            first_cause = "package_exit_before_pipe_drain"
            original_exit_status = str(self.original_exit_status)
            fixture_phase = "pipe_drain"
        return (
            f"SWAPZ_PACKAGE_TEST_TIMEOUT codec_variant={self.codec_variant} "
            f"operation={self.action} elapsed_seconds={self.elapsed:.3f} "
            f"budget_seconds={self.timeout:g} "
            f"budget_reason={self.budget_reason} "
            f"final_process_disposition={self.disposition} "
            f"original_process_exit_status={original_exit_status} "
            f"fixture_phase={fixture_phase} "
            f"recovery_disposition=journal_not_assessed "
            f"first_cause={first_cause}"
        )


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def copy_safe_package_file(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    shutil.copyfile(source, destination)
    destination.chmod(0o755 if source.stat().st_mode & 0o111 else 0o644)


def copy_safe_package_source(source, destination):
    """Build a hermetic package input tree with Git's safe file modes."""
    destination.mkdir(parents=True, exist_ok=True, mode=0o755)
    destination.chmod(0o755)
    for path in source.iterdir():
        if path.is_file() and not path.is_symlink():
            copy_safe_package_file(path, destination / path.name)


class PackageLifecycle(unittest.TestCase):
    def setUp(self):
        if os.geteuid() == 0:
            self.skipTest("package test requires nonroot (root test mode forbidden)")
        original_umask = os.umask(0o022)
        self.addCleanup(os.umask, original_umask)
        self.temp = tempfile.TemporaryDirectory(
            dir=BASE, prefix="swapz-package-fixture-")
        self.addCleanup(self.temp.cleanup)
        temp_root = Path(self.temp.name).resolve()
        self.repo_root = temp_root / "repository"
        self.repo_root.mkdir(mode=0o700)
        copy_safe_package_file(ROOT / "dkms.conf", self.repo_root / "dkms.conf")
        copy_safe_package_source(ROOT / "packaging", self.repo_root / "packaging")
        source_root = self.repo_root / "src"
        source_root.mkdir(mode=0o755)
        source_root.chmod(0o755)
        copy_safe_package_source(ROOT / "src/kernel", self.repo_root / "src/kernel")
        self.script = self.repo_root / "packaging/package-dkms.sh"
        self.home = (self.repo_root / "build/tests/package-sandbox" /
                     temp_root.name)
        self.home.mkdir(parents=True, mode=0o700)
        self.build = self.home / "build"
        self.bin = self.home / "bin"
        self.build.mkdir()
        self.bin.mkdir()
        self.kernel_release = "6.12.0-swapz-test"
        modules_root = self.home / "lib/modules"
        modules_root.mkdir(parents=True, mode=0o755)
        modules_root.chmod(0o755)
        kernel_tree = modules_root / self.kernel_release
        kernel_tree.mkdir(mode=0o755)
        kernel_tree.chmod(0o755)
        headers = kernel_tree / "build"
        headers.mkdir(mode=0o755)
        headers.chmod(0o755)
        (headers / "Makefile").write_text(
            ".PHONY: all modules clean\n"
            # Kbuild assigns this itself; only a leaked override keeps it empty.
            "KERNELRELEASE := " + self.kernel_release + "\n"
            "all:\n\t@:\n"
            "modules:\n"
            "\t@test -n \"$(KERNELRELEASE)\"\n"
            "\t@test -f \"$(M)/swapz-version.h\"\n"
            "\t@test -f \"$(M)/swapz-build-info.h\"\n"
            "\t@printf 'synthetic-dkms-module\\n' > \"$(M)/dm-swapz.ko\"\n"
            "clean:\n\t@rm -f \"$(M)/dm-swapz.ko\"\n")
        self.headers_makefile = headers / "Makefile"
        self.installed_module = (
            self.home / "lib/modules" / self.kernel_release /
            "updates/dkms/dm-swapz.ko")

        self.build_info = self.build / "source-build-info.h"
        self.build_info.write_text(
            f'#define SWAPZ_BUILD_SOURCE_SHA "{SOURCE_SHA}"\n'
            "#define SWAPZ_BUILD_SOURCE_CLEAN 1\n"
            '#define SWAPZ_BUILD_SOURCE_CLEAN_STRING "1"\n')
        self.build_info.chmod(0o600)
        self.cli = self.build / "swapzctl"
        self.cli.write_text(
            "#!/bin/sh\n"
            "case \"$1:$2\" in\n"
            f"  version:) echo 'swapz {VERSION}';;\n"
            "  status:) exit 0;;\n"
            "  primary:start) echo 'BLOCKED: primary-swap provisioning, activation, teardown and recovery remain disabled pending qualification' >&2; exit 2;;\n"
            "  primary:systemd-units) printf '%s %s\\n' \"$SWAPZ_TEST_DEVICE_UNIT\" \"$SWAPZ_TEST_SWAP_UNIT\";;\n"
            "  format:*) exit 2;;\n"
            "  *) exit 2;;\n"
            "esac\n")
        self.cli.chmod(0o755)
        self.oracle = self.build / "device-roundtrip"
        self.oracle.write_text("#!/bin/sh\nexit 0\n")
        self.oracle.chmod(0o755)
        self.module = self.build / "dm-swapz.ko"
        self.module.write_bytes(b"synthetic-qualified-dm-swapz-module\n")
        self.module.chmod(0o600)
        self.report = self.home / "qualification.json"
        self.write_report()

        self.dkms_state = self.home / "dkms.state"
        self.dkms_log = self.home / "dkms.log"
        self.dkms_build_log = self.home / "dkms-build" / "build" / "make.log"
        self.fail_marker = self.home / "fail.once"
        self.tamper_marker = self.home / "tamper.once"
        self.depmod_fail_marker = self.home / "depmod-fail.once"
        self.systemctl_fail_marker = self.home / "systemctl-fail.once"
        self.systemctl_log = self.home / "systemctl.log"
        self.remove_sleep_marker = self.home / "remove-sleep.once"
        self.module_lookup_saw_cli_marker = self.home / "module-lookup-saw-cli"
        self.cert = self.home / "MOK.der"
        self.cert.write_text("certificate")
        self.write_fake_tools()

        self.prefix = self.home / "usr/local"
        self.env = dict(
            os.environ,
            PATH=str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            SWAPZ_PACKAGE_TEST_ROOT=str(self.home),
            SWAPZ_TEST_BUILD_INFO=str(self.build_info),
            SWAPZ_TEST_CLI_ARTIFACT=str(self.cli),
            SWAPZ_TEST_ORACLE_ARTIFACT=str(self.oracle),
            SWAPZ_TEST_MODULE_ARTIFACT=str(self.module),
            SWAPZ_TEST_QUALIFICATION_REPORT=str(self.report),
            SWAPZ_TEST_KERNEL_RELEASE=self.kernel_release,
            SWAPZ_DKMS_STATE=str(self.dkms_state),
            SWAPZ_DKMS_LOG=str(self.dkms_log),
            SWAPZ_TEST_DKMS_BUILD_LOG=str(self.dkms_build_log),
            SWAPZ_FAKE_DKMS_BUILD_DIAGNOSTIC="0",
            SWAPZ_DKMS_FAIL_MARKER=str(self.fail_marker),
            SWAPZ_DEPMOD_TAMPER_MARKER=str(self.tamper_marker),
            SWAPZ_DEPMOD_FAIL_MARKER=str(self.depmod_fail_marker),
            SWAPZ_SYSTEMCTL_FAIL_MARKER=str(self.systemctl_fail_marker),
            SWAPZ_SYSTEMCTL_LOG=str(self.systemctl_log),
            SWAPZ_REMOVE_SLEEP_MARKER=str(self.remove_sleep_marker),
            SWAPZ_TEST_INSTALLED_MODULE=str(self.installed_module),
            SWAPZ_TEST_INSTALLED_CLI=str(self.home / "usr/local/sbin/swapzctl"),
            SWAPZ_MODULE_LOOKUP_SAW_CLI_MARKER=str(
                self.module_lookup_saw_cli_marker),
            SWAPZ_FAKE_MODULE_LOOKUP_FAIL_AFTER_BUILDS="0",
            SWAPZ_FAKE_DKMS_MODULE_SUFFIX="",
            SWAPZ_FAKE_DKMS_EXTRA_MODULE_SUFFIX="",
            SWAPZ_FAKE_REMOVE_RETAIN_SUFFIX="",
            SWAPZ_FAKE_REMOVE_KEEP_STATE="0",
            SWAPZ_FAKE_DKMS_STATUS_OVERRIDE="",
            SWAPZ_FAKE_DKMS_OTHER_KERNEL="",
            SWAPZ_TEST_DKMS_VERSION=VERSION,
            SWAPZ_FAKE_STATUS_FAIL_AFTER_BUILDS="0",
            SWAPZ_TEST_FAIL_TRANSACTION_PHASE="never",
            SWAPZ_TEST_FAIL_TRANSACTION_AFTER_RENAME_PHASE="never",
            SWAPZ_TEST_TRANSACTION_CLEANUP_FAILURE="never",
            SWAPZ_TEST_PAUSE_TRANSACTION_CLEANUP="0",
            SWAPZ_FAKE_FAIL_AT="never",
            SWAPZ_FAKE_BUILD_SLEEP="0",
            SWAPZ_FAKE_REMOVE_SLEEP="0",
            SWAPZ_FAKE_DEPMOD_FAIL_ONCE="0",
            SWAPZ_FAKE_SYSTEMCTL_FAIL_ONCE="0",
            SWAPZ_FAKE_TAMPER_INSTALLED="0",
            SWAPZ_FAKE_TAMPER_BEFORE_CLI="0",
            SWAPZ_TEST_INSTALLED_HELPER=str(
                self.home / "usr/local/libexec/swapz/device-roundtrip"),
            SWAPZ_TAMPER_BEFORE_CLI_MARKER=str(
                self.home / "tamper-before-cli.once"),
            SWAPZ_FAKE_SECURE_BOOT="disabled",
            SWAPZ_FAKE_SECURE_BOOT_STATUS="0",
            SWAPZ_FAKE_MOK_ENROLLED="1",
            SWAPZ_FAKE_SIGNATURE_VALID="1",
            SWAPZ_FAKE_SIG_KEY="ABCD",
            SWAPZ_FAKE_VERMAGIC=self.kernel_release,
            SWAPZ_FAKE_VERMAGIC_EXIT="0",
            SWAPZ_FAKE_MODULE_LOOKUP_EXIT="0",
            SWAPZ_MOK_CERT=str(self.cert),
        )

    def write_report(self):
        self.report.write_text(json.dumps({
            "schema": "swapz-test-results-v1",
            "kernel_release": self.kernel_release,
            "source_sha": SOURCE_SHA,
            "tested_commit_sha": SOURCE_SHA,
            "overall": "PASS",
            "qualification": "RAM_BACKED_NULL_BLK_ONLY",
            "stages": [{"name": name, "status": "PASS", "exit_code": 0}
                       for name in STAGES],
            "qualified_artifacts": {
                "status": "AVAILABLE",
                "formatter_sha256": sha256(self.cli),
                "module_sha256": sha256(self.module),
                "oracle_sha256": sha256(self.oracle),
            },
        }, sort_keys=True) + "\n")
        # These are synthetic trusted package inputs. Keep their mode safe
        # even when the test runner inherits a group-writable umask.
        self.report.chmod(0o600)

    def write_synthetic_signed_module(self):
        signature = b"synthetic-cms-signature"
        signature_header = bytes((0, 0, 2, 0, 0, 0, 0, 0))
        signature_header += len(signature).to_bytes(4, "big")
        self.module.write_bytes(
            b"synthetic-qualified-dm-swapz-module\n" +
            signature + signature_header +
            b"~Module signature appended~\n")
        self.module.chmod(0o600)
        self.write_report()

    def tool(self, name, content):
        path = self.bin / name
        path.write_text(content)
        path.chmod(0o755)

    def write_fake_tools(self):
        self.tool("dkms", r'''#!/usr/bin/env bash
set -eu
cmd=$1
printf '%s\n' "$cmd" >> "$SWAPZ_DKMS_LOG"
if [[ "$cmd" == "$SWAPZ_FAKE_FAIL_AT" && ! -e "$SWAPZ_DKMS_FAIL_MARKER" ]]; then
  : > "$SWAPZ_DKMS_FAIL_MARKER"
  if [[ "$cmd" == build && "$SWAPZ_FAKE_DKMS_BUILD_DIAGNOSTIC" != 0 ]]; then
    mkdir -p "$(dirname "$SWAPZ_TEST_DKMS_BUILD_LOG")"
    if [[ "$SWAPZ_FAKE_DKMS_BUILD_DIAGNOSTIC" == oversized ]]; then
      python3 - "$SWAPZ_TEST_DKMS_BUILD_LOG" <<'PY'
from pathlib import Path
import sys
Path(sys.argv[1]).write_bytes(
    b"FIRST_COMPILER_FAILURE\n" + b"x" * 300000 +
    b"\nLAST_COMPILER_FAILURE\n")
PY
    else
      printf 'make: *** No targets. Stop.\n' > "$SWAPZ_TEST_DKMS_BUILD_LOG"
    fi
    printf 'synthetic dkms build command failure\n' >&2
  fi
  exit 44
fi
if [[ "$cmd" == remove && "$SWAPZ_FAKE_REMOVE_SLEEP" != 0 &&
      ! -e "$SWAPZ_REMOVE_SLEEP_MARKER" ]]; then
  : > "$SWAPZ_REMOVE_SLEEP_MARKER"
  sleep "$SWAPZ_FAKE_REMOVE_SLEEP"
fi
case "$cmd" in
  status)
    status_threshold="${SWAPZ_FAKE_STATUS_FAIL_AFTER_BUILDS:-0}"
    if [[ "$status_threshold" != 0 ]]; then
      build_count="$(grep -c '^build$' "$SWAPZ_DKMS_LOG" 2>/dev/null || true)"
      (( build_count < status_threshold )) || exit 62
    fi
    if [[ -n "$SWAPZ_FAKE_DKMS_STATUS_OVERRIDE" ]]; then
      printf '%s\n' "$SWAPZ_FAKE_DKMS_STATUS_OVERRIDE"
    elif [[ -f "$SWAPZ_DKMS_STATE" ]]; then
      # A registration belongs to the kernel it was installed for, which need
      # not be the running one. A -k query hides every other kernel.
      registered="$(cat "$SWAPZ_DKMS_STATE.kernel" 2>/dev/null ||
        printf '%s' "$SWAPZ_TEST_KERNEL_RELEASE")"
      case " $* " in
        *" -k $registered "*) ;;
        *" -k "*) exit 0 ;;
      esac
      # DKMS 3.x compares its build with the installed image and says so.
      note=""
      if [[ -f "$SWAPZ_TEST_INSTALLED_MODULE" ]] &&
         [[ "$(cat "$SWAPZ_TEST_INSTALLED_MODULE" | tr -d '\0')" != dkms-rebuilt-not-qualified ]]; then
        note=" (Differences between built and installed modules)"
      fi
      printf 'swapz/%s, %s, x86_64: installed%s\n' \
        "$SWAPZ_TEST_DKMS_VERSION" "$registered" "$note"
    fi
    # Real DKMS -k hides registrations for other installed kernels.
    # Model both the filtered and all-kernels status queries explicitly.
    if [[ -n "${SWAPZ_FAKE_DKMS_OTHER_KERNEL:-}" ]]; then
      case " $* " in
        *" -k "*) ;;
        *) printf 'swapz/%s, %s, x86_64: installed\n' \
             "$SWAPZ_TEST_DKMS_VERSION" "$SWAPZ_FAKE_DKMS_OTHER_KERNEL" ;;
      esac
    fi
    # Print the exact installed record, then fail the producer.
    if [[ "${SWAPZ_FAKE_DKMS_STATUS_EXIT:-0}" != 0 ]]; then
      exit "$SWAPZ_FAKE_DKMS_STATUS_EXIT"
    fi
    ;;
  add) printf 'added\n' > "$SWAPZ_DKMS_STATE" ;;
  build)
    [[ -f "$SWAPZ_DKMS_STATE" ]]
    if [[ "$SWAPZ_FAKE_BUILD_SLEEP" != 0 ]]; then sleep "$SWAPZ_FAKE_BUILD_SLEEP"; fi
    ;;
  install)
    [[ -f "$SWAPZ_DKMS_STATE" ]]
    # Register for the kernel named by -k, exactly as real DKMS does.
    [[ "$6" == -k && -n "$7" ]]
    printf '%s' "$7" > "$SWAPZ_DKMS_STATE.kernel"
    module_path="$SWAPZ_TEST_INSTALLED_MODULE${SWAPZ_FAKE_DKMS_MODULE_SUFFIX:-}"
    mkdir -p "$(dirname "$module_path")"
    printf 'dkms-rebuilt-not-qualified\n' > "$module_path"
    if [[ -n "$SWAPZ_FAKE_DKMS_EXTRA_MODULE_SUFFIX" ]]; then
      printf 'other-dkms-image\n' > \
        "$SWAPZ_TEST_INSTALLED_MODULE$SWAPZ_FAKE_DKMS_EXTRA_MODULE_SUFFIX"
    fi
    ;;
  remove)
    if [[ "$SWAPZ_FAKE_REMOVE_KEEP_STATE" != 1 ]]; then
      rm -f "$SWAPZ_DKMS_STATE" "$SWAPZ_DKMS_STATE.kernel" \
        "$SWAPZ_TEST_INSTALLED_MODULE"*
    fi
    if [[ -n "$SWAPZ_FAKE_REMOVE_RETAIN_SUFFIX" ]]; then
      mkdir -p "$(dirname "$SWAPZ_TEST_INSTALLED_MODULE")"
      printf 'orphaned-foreign-module\n' > \
        "$SWAPZ_TEST_INSTALLED_MODULE$SWAPZ_FAKE_REMOVE_RETAIN_SUFFIX"
    fi
    ;;
  *) exit 2 ;;
esac
''')
        self.tool("depmod", r'''#!/usr/bin/env bash
set -eu
printf 'depmod\n' >> "$SWAPZ_DKMS_LOG"
printf '%s\n' "${1:-}" >> "$SWAPZ_DKMS_LOG.depmod-kernels"
if [[ "$SWAPZ_FAKE_DEPMOD_FAIL_ONCE" == 1 && ! -e "$SWAPZ_DEPMOD_FAIL_MARKER" ]]; then
  : > "$SWAPZ_DEPMOD_FAIL_MARKER"
  exit 45
fi
if [[ "$SWAPZ_FAKE_TAMPER_INSTALLED" == 1 && ! -e "$SWAPZ_DEPMOD_TAMPER_MARKER" ]]; then
  : > "$SWAPZ_DEPMOD_TAMPER_MARKER"
  printf 'tampered-after-depmod\n' > "$SWAPZ_TEST_INSTALLED_MODULE"
fi
''')
        self.tool("modinfo", r'''#!/usr/bin/env bash
set -eu
if [[ "$1" == -F && "$2" == vermagic ]]; then
  printf '%s test SMP\n' "$SWAPZ_FAKE_VERMAGIC"
  exit "${SWAPZ_FAKE_VERMAGIC_EXIT:-0}"
elif [[ "$1" == -F && "$2" == sig_key ]]; then
  printf '%s\n' "$SWAPZ_FAKE_SIG_KEY"
elif [[ "$1" == -k && "$3" == -n && "$4" == dm_swapz ]]; then
  # Module lookup is per kernel: only the owning kernel has this image.
  case "$SWAPZ_TEST_INSTALLED_MODULE" in
    */"$2"/updates/dkms/*) ;;
    *) exit 1 ;;
  esac
  [[ -f "$SWAPZ_TEST_INSTALLED_MODULE" ]] || exit 1
  threshold="${SWAPZ_FAKE_MODULE_LOOKUP_FAIL_AFTER_BUILDS:-0}"
  if [[ "$threshold" != 0 ]]; then
    build_count="$(grep -c '^build$' "$SWAPZ_DKMS_LOG" 2>/dev/null || true)"
    if (( build_count >= threshold )); then
      if [[ -e "$SWAPZ_TEST_INSTALLED_CLI" ]]; then
        : > "$SWAPZ_MODULE_LOOKUP_SAW_CLI_MARKER"
      fi
      exit 61
    fi
  fi
  printf '%s\n' "${SWAPZ_FAKE_MODULE_LOOKUP:-$SWAPZ_TEST_INSTALLED_MODULE}"
  exit "${SWAPZ_FAKE_MODULE_LOOKUP_EXIT:-0}"
else
  exit 1
fi
''')
        self.tool("mokutil", r'''#!/usr/bin/env bash
set -eu
case "${1:-}" in
  --sb-state)
    case "$SWAPZ_FAKE_SECURE_BOOT" in
      enabled) echo 'SecureBoot enabled';;
      enabled-shim-validation-disabled)
        printf '%s\n' 'SecureBoot enabled' 'SecureBoot validation is disabled in shim';;
      disabled) echo 'SecureBoot disabled';;
      setup-mode) printf '%s\n' 'SecureBoot disabled' 'Platform is in Setup Mode';;
      ambiguous) printf '%s\n' 'SecureBoot disabled' 'SecureBoot enabled';;
      efi-variables-unavailable)
        echo 'EFI variables are not supported on this system' >&2;;
      *) echo 'unknown';;
    esac
    exit "${SWAPZ_FAKE_SECURE_BOOT_STATUS:-0}"
    ;;
  --ignore-keyring)
    [[ $# == 3 && "$2" == --test-key ]] || exit 2
    if [[ "$SWAPZ_FAKE_MOK_ENROLLED" == 1 ]]; then
      printf '%s is already enrolled\n' "$3"
      exit 1
    fi
    printf '%s is not enrolled\n' "$3"
    exit 0
    ;;
  *) exit 2 ;;
esac
''')
        self.tool("openssl", r'''#!/usr/bin/env bash
set -eu
case "${1:-}" in
  x509)
    output=""
    while (( $# > 0 )); do
      if [[ "$1" == -out ]]; then
        output="$2"
        shift 2
      else
        shift
      fi
    done
    if [[ -n "$output" ]]; then
      printf '%s\n' '-----BEGIN CERTIFICATE-----' 'synthetic' \
        '-----END CERTIFICATE-----' > "$output"
    else
      printf '%s\n' '-----BEGIN CERTIFICATE-----' 'synthetic' \
        '-----END CERTIFICATE-----'
    fi
    ;;
  cms)
    mode=""
    for argument in "$@"; do
      case "$argument" in
        -cmsout) mode=describe ;;
        -verify) mode=verify ;;
      esac
    done
    case "$mode" in
      describe)
        cat <<'CMS'
encapContentInfo:
  eContentType: pkcs7-data (1.2.840.113549.1.7.1)
  eContent: <ABSENT>
CMS
        ;;
      verify)
        [[ "${SWAPZ_FAKE_SIGNATURE_VALID:-0}" == 1 ]] || exit 47
        ;;
      *) exit 2 ;;
    esac
    ;;
  *) exit 2 ;;
esac
''')
        self.tool("kmodsign", "#!/bin/sh\nexit 77\n")
        self.tool("sudo", "#!/bin/sh\n[ \"$1\" = -n ] && shift\nexec \"$@\"\n")
        self.tool("systemctl", r'''#!/usr/bin/env bash
set -eu
printf '%s\n' "$*" >> "$SWAPZ_SYSTEMCTL_LOG"
case "${1:-}" in
  daemon-reload)
    if [[ "$SWAPZ_FAKE_SYSTEMCTL_FAIL_ONCE" == 1 &&
          ! -e "$SWAPZ_SYSTEMCTL_FAIL_MARKER" ]]; then
      : > "$SWAPZ_SYSTEMCTL_FAIL_MARKER"
      exit 46
    fi
    if [[ "${SWAPZ_TEST_ASSERT_CLI_ABSENT_AT_RELOAD:-0}" == 1 &&
          -e "$SWAPZ_TEST_INSTALLED_CLI" ]]; then
      exit 57
    fi
    if [[ "$SWAPZ_FAKE_TAMPER_BEFORE_CLI" == 1 &&
          ! -e "$SWAPZ_TAMPER_BEFORE_CLI_MARKER" &&
          -f "$SWAPZ_TEST_INSTALLED_HELPER" ]]; then
      : > "$SWAPZ_TAMPER_BEFORE_CLI_MARKER"
      printf 'tampered-after-reload\n' > "$SWAPZ_TEST_INSTALLED_HELPER"
    fi
    ;;
  is-active)
    [[ "${SWAPZ_FAKE_SYSTEMCTL_QUERY_FAILURE:-0}" != 1 ]] || exit 48
    if [[ "${SWAPZ_FAKE_ACTIVE_SYSTEMD_UNIT:-}" == "${2:-}" ]]; then
      printf 'active\n'
      exit 0
    fi
    printf 'inactive\n'
    exit 3
    ;;
  is-enabled)
    [[ "${SWAPZ_FAKE_SYSTEMCTL_QUERY_FAILURE:-0}" != 1 ]] || exit 49
    if [[ "${SWAPZ_FAKE_ENABLED_SYSTEMD_UNIT:-}" == "${2:-}" ]]; then
      printf 'enabled\n'
      exit 0
    fi
    case "${2:-}" in
      *.swap) printf 'static\n'; exit 0 ;;
      *) printf 'disabled\n'; exit 1 ;;
    esac
    ;;
  *) exit 2 ;;
esac
''')
        self.tool(
            "systemd-escape",
            "#!/bin/sh\nprintf '%s\\n' 'dev-mapper-swapz\\x2dprimary.swap'\n")

    def invoke(self, action, extra=None, timeout=None):
        env = dict(self.env)
        if extra:
            env.update(extra)
        codec_variant = package_codec_variant(env)
        if timeout is None:
            if (codec_variant in COMPRESSED_DKMS_SUFFIXES or
                    codec_variant == "mixed"):
                timeout = COMPRESSED_DKMS_TRANSACTION_TIMEOUT_SECONDS
                budget_reason = "compressed_dkms_durable_io"
            else:
                timeout = PACKAGE_TRANSACTION_TIMEOUT_SECONDS
                budget_reason = "ordinary_fixture_watchdog"
        else:
            budget_reason = "explicit_test_watchdog"

        command = ["bash", str(self.script), action, str(self.prefix)]
        start_time = time.monotonic()
        process = subprocess.Popen(
            command, cwd=self.repo_root, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            # communicate can time out on inherited pipes after the shell
            # already failed; capture its first exit before killing the group.
            original_exit_status = process.poll()
            # The timed-out shell's children must not outlive the sandbox.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            # Reap the direct package shell independently of pipe drainage.
            # A descendant blocked in uninterruptible filesystem I/O can retain
            # inherited stdout/stderr after SIGKILL is pending; communicate()
            # would wait for that pipe EOF before it reaches wait().
            try:
                process.wait(
                    timeout=PACKAGE_PROCESS_GROUP_REAP_TIMEOUT_SECONDS)
                disposition = f"reaped_exit_{process.returncode}"
            except subprocess.TimeoutExpired:
                disposition = "kill_sent_reap_timeout"
            finally:
                for stream in (process.stdout, process.stderr):
                    if stream is not None and not stream.closed:
                        stream.close()
            raise PackageInvocationTimeout(
                action, codec_variant, timeout, budget_reason,
                time.monotonic() - start_time, disposition,
                original_exit_status) from None
        finally:
            if process.poll() is not None:
                for stream in (process.stdout, process.stderr):
                    if stream is not None and not stream.closed:
                        stream.close()
        return subprocess.CompletedProcess(
            command, process.returncode, stdout, stderr)

    KERNEL_SUPPORT = {
        "usr/local/sbin/swapz-primary-kernel": ("swapz-primary-kernel", 0o755),
        "usr/local/lib/systemd/system/swapz-primary-kernel.service":
            ("swapz-primary-kernel.service", 0o644),
        "etc/kernel/postinst.d/zz-swapz": ("swapz-kernel-hook", 0o755),
        "etc/kernel/header_postinst.d/zz-swapz": ("swapz-kernel-hook", 0o755),
    }

    def remove_from_installed_package(self, *paths):
        """Turn the installed package into one from before these files existed."""
        for path in paths:
            path.unlink()
        manifest = (self.home / "usr/src" / ("swapz-" + VERSION) /
                    ".swapz-binaries.sha256")
        manifest.write_text("".join(
            line for line in manifest.read_text().splitlines(keepends=True)
            if not line.rstrip().endswith(tuple(str(path) for path in paths))))

    def kernel_support_paths(self):
        return [self.home / name for name in self.KERNEL_SUPPORT]

    def assert_absent(self):
        for path in self.kernel_support_paths():
            self.assertFalse(path.exists(), path.name)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertFalse((self.prefix / "sbin/swapz-primary-runtime-health").exists())
        self.assertFalse((self.prefix / "lib/systemd/system/swapz-primary-runtime-health.service").exists())
        self.assertFalse(
            (self.home / "usr/src" / ("swapz-" + VERSION)).exists())
        self.assertFalse(self.installed_module.exists())

    def assert_installed_exact(self):
        for name, (source, mode) in self.KERNEL_SUPPORT.items():
            self.assertEqual(
                (self.home / name).read_text(),
                (self.repo_root / "packaging" / source).read_text().replace(
                    "@SWAPZ_SBINDIR@", str(self.prefix / "sbin")))
            self.assertEqual((self.home / name).stat().st_mode & 0o777, mode)
        self.assertEqual(
            (self.prefix / "sbin/swapzctl").read_bytes(),
            self.cli.read_bytes())
        self.assertEqual(
            (self.prefix / "sbin/swapz-primary-runtime-health").read_bytes(),
            (self.repo_root / "packaging/swapz-primary-runtime-health").read_bytes())
        self.assertEqual(
            (self.prefix / "lib/systemd/system/swapz-primary-runtime-health.service").read_text(),
            (self.repo_root / "packaging/swapz-primary-runtime-health.service").read_text().replace(
                "@SWAPZ_SBINDIR@", str(self.prefix / "sbin")))
        self.assertEqual(
            (self.prefix / "libexec/swapz/device-roundtrip").read_bytes(),
            self.oracle.read_bytes())
        self.assertEqual(
            (self.prefix / "libexec/swapz/dm-swapz.ko").read_bytes(),
            self.module.read_bytes())
        self.assertEqual(
            self.installed_module.read_bytes(), self.module.read_bytes())

    def installed_package_state(self):
        """Fingerprint complete installed package trees used by rollback."""
        package_entries = [self.dkms_state]
        for package_root in (
                self.prefix,
                self.home / "etc/kernel",
                self.home / "usr/src" / ("swapz-" + VERSION),
                self.installed_module.parent):
            if not package_root.exists() and not package_root.is_symlink():
                continue
            package_entries.append(package_root)
            if package_root.is_symlink() or not package_root.is_dir():
                continue
            package_entries.extend(package_root.rglob("*"))

        snapshot = {}
        for package_path in package_entries:
            if not package_path.exists() and not package_path.is_symlink():
                continue
            metadata = package_path.lstat()
            relative_name = str(package_path.relative_to(self.home))
            common_identity = (
                stat.S_IMODE(metadata.st_mode), metadata.st_uid,
                metadata.st_gid, metadata.st_nlink)
            if stat.S_ISREG(metadata.st_mode):
                identity = ("file", *common_identity, sha256(package_path))
            elif stat.S_ISDIR(metadata.st_mode):
                identity = ("directory", *common_identity)
            elif stat.S_ISLNK(metadata.st_mode):
                identity = (
                    "symlink", *common_identity,
                    hashlib.sha256(os.fsencode(
                        os.readlink(package_path))).hexdigest())
            else:
                identity = (
                    "special", stat.S_IFMT(metadata.st_mode),
                    *common_identity, metadata.st_rdev)
            snapshot[relative_name] = identity
        return snapshot

    def uninstall_transactions(self):
        transaction_parent = self.home / "transactions"
        if not transaction_parent.exists():
            return []
        return sorted(transaction_parent.glob("swapz-uninstall.*"))

    def test_package_invoke_timeout_reaps_descendants(self):
        # A timed-out fixture must not write into a sandbox after its cleanup.
        ready_marker = self.home / "timeout-child-ready"
        late_marker = self.home / "timeout-child-late"
        fixture = self.home / "timeout-fixture.sh"
        fixture.write_text(
            "#!/bin/sh\n"
            ": > \"$SWAPZ_PACKAGE_TEST_ROOT/timeout-child-ready\"\n"
            "(\n"
            "  sleep 2\n"
            "  : > \"$SWAPZ_PACKAGE_TEST_ROOT/timeout-child-late\"\n"
            ") &\n"
            "while :; do sleep 30; done\n")
        original_script = self.script
        try:
            self.script = fixture
            with self.assertRaises(PackageInvocationTimeout) as caught:
                self.invoke(
                    "install", {
                        "SWAPZ_FAKE_DKMS_MODULE_SUFFIX": ".xz",
                        # A malformed extra suffix must never be echoed.
                        "SWAPZ_FAKE_DKMS_EXTRA_MODULE_SUFFIX": str(self.home),
                    }, timeout=1)
            diagnostic = str(caught.exception)
            self.assertEqual(
                caught.exception.cmd, ["bash", "package-dkms.sh", "install"])
            self.assertGreaterEqual(caught.exception.elapsed, 1)
            for expected in (
                    "codec_variant=.xz",
                    "operation=install",
                    "elapsed_seconds=",
                    "budget_seconds=1",
                    "budget_reason=explicit_test_watchdog",
                    "final_process_disposition=reaped_exit_-9",
                    "original_process_exit_status=still_running",
                    "fixture_phase=command_watchdog",
                    "recovery_disposition=journal_not_assessed",
                    "first_cause=fixture_watchdog_expired"):
                self.assertIn(expected, diagnostic)
            self.assertNotIn(str(self.home), diagnostic)
        finally:
            self.script = original_script
        self.assertTrue(ready_marker.exists(), "timeout fixture never started")
        # Exceed the child's entire sleep even if startup reached the deadline.
        time.sleep(2.1)
        self.assertFalse(late_marker.exists(), "timed-out descendant survived")

    def test_timeout_reaps_shell_without_waiting_for_descendant_pipe_eof(self):
        # Model a descendant whose inherited pipe remains open after the direct
        # shell receives SIGKILL. Direct-shell reaping must not depend on EOF.
        child_pid_file = self.home / "stuck-pipe-child.pid"
        fixture = self.home / "stuck-pipe-fixture.sh"
        fixture.write_text(
            "#!/bin/sh\n"
            "python3 -c 'import time; time.sleep(30)' &\n"
            "printf '%s\\n' \"$!\" > "
            "\"$SWAPZ_PACKAGE_TEST_ROOT/stuck-pipe-child.pid\"\n"
            "while :; do sleep 30; done\n")
        original_script = self.script
        child_pid = None

        def kill_direct_shell_only(process_group_id, requested_signal):
            # Test seam: leave the descendant alive with inherited pipes open.
            os.kill(process_group_id, requested_signal)

        try:
            self.script = fixture
            start_time = time.monotonic()
            with mock.patch.object(
                    os, "killpg", side_effect=kill_direct_shell_only):
                with self.assertRaises(PackageInvocationTimeout) as caught:
                    self.invoke("install", timeout=1)
            elapsed = time.monotonic() - start_time
            diagnostic = str(caught.exception)
            self.assertLess(
                elapsed, PACKAGE_PROCESS_GROUP_REAP_TIMEOUT_SECONDS,
                "direct-shell reap waited for descendant pipe EOF")
            self.assertIn(
                "final_process_disposition=reaped_exit_-9", diagnostic)
            self.assertIn(
                "original_process_exit_status=still_running", diagnostic)
            self.assertIn("fixture_phase=command_watchdog", diagnostic)
            self.assertIn(
                "recovery_disposition=journal_not_assessed", diagnostic)
            self.assertNotIn(str(self.home), diagnostic)
        finally:
            self.script = original_script
            if child_pid_file.exists():
                child_pid_text = child_pid_file.read_text().strip()
                if child_pid_text.isdecimal():
                    child_pid = int(child_pid_text)
            if child_pid is not None:
                try:
                    os.kill(child_pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def test_package_exit_before_pipe_drain_preserves_original_failure(self):
        # A child retaining a pipe must not hide the package shell's exit 74.
        # The test watchdog still kills its process group and reaps the shell.
        late_marker = self.home / "exit-before-drain-late"
        fixture = self.home / "exit-before-drain.sh"
        fixture.write_text(
            "#!/bin/sh\n"
            "(\n"
            "  sleep 2\n"
            "  : > \"$SWAPZ_PACKAGE_TEST_ROOT/exit-before-drain-late\"\n"
            ") &\n"
            "exit 74\n")
        original_script = self.script
        try:
            self.script = fixture
            with self.assertRaises(PackageInvocationTimeout) as caught:
                self.invoke("uninstall", timeout=1)
            diagnostic = str(caught.exception)
            self.assertIn("operation=uninstall", diagnostic)
            self.assertIn("original_process_exit_status=74", diagnostic)
            self.assertIn("fixture_phase=pipe_drain", diagnostic)
            self.assertIn("recovery_disposition=journal_not_assessed", diagnostic)
            self.assertIn("final_process_disposition=reaped_exit_74", diagnostic)
            self.assertIn("first_cause=package_exit_before_pipe_drain", diagnostic)
            self.assertNotIn("first_cause=fixture_watchdog_expired", diagnostic)
            self.assertNotIn(str(self.home), diagnostic)
        finally:
            self.script = original_script
        time.sleep(2.1)
        self.assertFalse(late_marker.exists(), "timed-out descendant survived")

    def test_package_lock_refuses_parallel_mutation(self):
        package_lock = self.home / "package.lock"
        package_lock.touch(mode=0o600)
        package_lock.chmod(0o600)
        with package_lock.open("r+", encoding="ascii") as held:
            fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.invoke("install")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(
                "another swapz package operation is active", result.stderr)
            self.assert_absent()

    def test_package_lock_metadata_is_fail_closed(self):
        package_lock = self.home / "package.lock"

        package_lock.touch(mode=0o600)
        package_lock.chmod(0o666)
        unsafe_mode = self.invoke("install")
        self.assertNotEqual(unsafe_mode.returncode, 0)
        self.assertIn("unsafe package lock file", unsafe_mode.stderr)
        self.assertEqual(package_lock.stat().st_mode & 0o777, 0o666)
        package_lock.unlink()

        package_lock.touch(mode=0o600)
        package_lock.chmod(0o600)
        hardlink = self.home / "package.lock.hardlink"
        os.link(package_lock, hardlink)
        hardlinked = self.invoke("install")
        self.assertNotEqual(hardlinked.returncode, 0)
        self.assertIn("unsafe package lock file", hardlinked.stderr)
        hardlink.unlink()
        package_lock.unlink()

        self.home.chmod(0o777)
        try:
            unsafe_directory = self.invoke("install")
            self.assertNotEqual(unsafe_directory.returncode, 0)
            self.assertIn("unsafe package lock directory",
                          unsafe_directory.stderr)
        finally:
            self.home.chmod(0o700)
        self.assert_absent()

    def test_package_lock_inode_swap_during_flock_is_refused(self):
        # The descriptor still refers to the original lock after the pathname
        # is replaced; no package mutation may use that obsolete lock inode.
        flock_binary = shutil.which("flock")
        self.assertIsNotNone(flock_binary)
        package_lock = self.home / "package.lock"
        package_lock.touch(mode=0o600)
        package_lock.chmod(0o600)
        self.tool("flock", f"""#!/usr/bin/env bash
set -eu
mv -- "$SWAPZ_PACKAGE_TEST_ROOT/package.lock" "$SWAPZ_PACKAGE_TEST_ROOT/old.package.lock"
(umask 077; : > "$SWAPZ_PACKAGE_TEST_ROOT/package.lock")
exec "{flock_binary}" "$@"
""")
        refused = self.invoke("install")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("package lock path changed while locked", refused.stderr)
        self.assert_absent()

    def test_clean_repeat_uninstall_and_reinstall(self):
        first = self.invoke("install")
        self.assertEqual(first.returncode, 0, first.stderr)
        binary = self.prefix / "sbin/swapzctl"
        snapshot = self.prefix / "libexec/swapz/dm-swapz.ko"
        self.assertEqual(binary.read_bytes(), self.cli.read_bytes())
        self.assertEqual(snapshot.read_bytes(), self.module.read_bytes())
        self.assertEqual(self.installed_module.read_bytes(), self.module.read_bytes())
        self.assertEqual(binary.stat().st_mode & 0o777, 0o755)
        self.assertEqual(self.installed_module.stat().st_mode & 0o777, 0o644)
        source = self.home / "usr/src" / ("swapz-" + VERSION)
        self.assertEqual(
            (source / "src/kernel/swapz-build-info.h").read_bytes(),
            self.build_info.read_bytes())
        self.assertIn(
            "source_sha=" + SOURCE_SHA,
            (source / ".swapz-qualification").read_text())

        before = self.dkms_log.read_text().splitlines()
        repeated = self.invoke("install")
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertIn("already matches", repeated.stdout)
        self.assertEqual(
            self.dkms_log.read_text().splitlines(), before + ["status", "status"])

        mapper = self.prefix / "lib/systemd/system/swapz-primary-mapper.service"
        verifier = self.prefix / "lib/systemd/system/swapz-primary-boot-verify.service"
        generator = self.prefix / "lib/systemd/system-generators/swapz-primary-generator"
        swap_unit = (
            self.prefix /
            "lib/systemd/system/dev-mapper-swapz\\x2dprimary.swap")
        self.assertIn("RefuseManualStart=yes", mapper.read_text())
        self.assertIn("observe", verifier.read_text())
        self.assertIn("primary systemd-units", generator.read_text())
        self.assert_installed_exact()
        health_unit = self.prefix / "lib/systemd/system/swapz-primary-runtime-health.service"
        self.assertIn("Restart=on-failure", health_unit.read_text())
        self.assertIn("What=/dev/mapper/swapz-primary", swap_unit.read_text())

        removed = self.invoke("uninstall")
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assert_absent()
        self.assertEqual(self.invoke("install").returncode, 0)
        removed_again = self.invoke("uninstall")
        self.assertEqual(removed_again.returncode, 0, removed_again.stderr)
        self.assert_absent()
        self.assertEqual(self.invoke("install").returncode, 0)

    def test_qualification_kernel_and_dkms_state_must_be_exact(self):
        report = json.loads(self.report.read_text())
        report["kernel_release"] = self.kernel_release + "-foreign"
        self.report.write_text(json.dumps(report, sort_keys=True) + "\n")
        self.report.chmod(0o600)
        wrong_kernel = self.invoke("install")
        self.assertNotEqual(wrong_kernel.returncode, 0)
        self.assertIn("qualification report is invalid", wrong_kernel.stderr)
        self.assert_absent()

        self.write_report()
        status_failure = self.invoke(
            "install", {"SWAPZ_FAKE_FAIL_AT": "status"})
        self.assertNotEqual(status_failure.returncode, 0)
        self.assertIn("cannot inspect current-kernel DKMS state",
                      status_failure.stderr)
        self.assertIn(
            "artifact=current_kernel_dkms_registration "
            "check=exact_installed_state expected=one_exact_installed_record "
            "observed=probe_failed command_status=44",
            status_failure.stderr,
        )
        self.assert_absent()

        self.fail_marker.unlink(missing_ok=True)
        self.assertEqual(self.invoke("install").returncode, 0)
        self.dkms_state.unlink()
        missing_state = self.invoke("install")
        self.assertNotEqual(missing_state.returncode, 0)
        self.assertIn("does not have an installed current-kernel DKMS state",
                      missing_state.stderr)
        self.assertIn("artifact=current_kernel_dkms_registration check=exact_installed_state", missing_state.stderr)
        self.assertIn("observed=missing_stale_or_ambiguous", missing_state.stderr)
        self.assert_installed_exact()

        missing_state_uninstall = self.invoke("uninstall")
        self.assertNotEqual(missing_state_uninstall.returncode, 0)
        self.assertIn("does not have an installed current-kernel DKMS state",
                      missing_state_uninstall.stderr)
        self.assert_installed_exact()

    def test_duplicate_nested_qualification_key_refuses_upgrade_before_mutation(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        installed_before = self.installed_package_state()
        dkms_log_before = self.dkms_log.read_bytes()

        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        canonical_report = self.report.read_text()
        module_digest = sha256(self.module)
        module_field = f'"module_sha256": "{module_digest}"'
        self.assertEqual(canonical_report.count(module_field), 1)
        conflicting_digest = "0" * 64
        self.report.write_text(canonical_report.replace(
            module_field,
            f'"module_sha256": "{conflicting_digest}", {module_field}',
            1))
        self.report.chmod(0o600)

        refused = self.invoke("install")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("field=duplicate_json_key", refused.stderr)
        self.assertIn(
            "expected=unique-key-per-object observed=module_sha256",
            refused.stderr)
        self.assertNotIn(str(self.home), refused.stderr)
        self.assertEqual(self.installed_package_state(), installed_before)
        self.assertEqual(self.dkms_log.read_bytes(), dkms_log_before)
        self.assertFalse(list(
            (self.home / "transactions").glob("swapz-package.*")))

        # Correcting only the invalid report restores ordinary upgrade admission.
        self.report.write_text(canonical_report)
        self.report.chmod(0o600)
        restored = self.invoke("install")
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assert_installed_exact()

    def test_mismatched_compiled_source_provenance_is_attributed(self):
        foreign_source = "f" * 40
        self.build_info.write_text(
            f'#define SWAPZ_BUILD_SOURCE_SHA "{foreign_source}"\n'
            "#define SWAPZ_BUILD_SOURCE_CLEAN 1\n"
            '#define SWAPZ_BUILD_SOURCE_CLEAN_STRING "1"\n')
        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("build provenance does not match", result.stderr)
        self.assertIn("artifact=qualified_kernel_build_info check=source_provenance", result.stderr)
        self.assertIn(f"expected_source_sha={SOURCE_SHA}", result.stderr)
        self.assertIn(f"observed_source_sha={foreign_source}", result.stderr)
        self.assertIn("next=inspect_qualification_and_build_info_read_only", result.stderr)
        self.assertNotIn(str(self.home), result.stderr)
        self.assert_absent()

    def test_uninstall_dkms_status_query_failure_preserves_package(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        failed = self.invoke("uninstall", {"SWAPZ_FAKE_FAIL_AT": "status"})
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("cannot inspect current-kernel DKMS state before package removal",
                      failed.stderr)
        self.assertIn(
            "artifact=current_kernel_dkms_registration "
            "check=exact_installed_state expected=one_exact_installed_record "
            "observed=probe_failed command_status=44",
            failed.stderr,
        )
        self.assert_installed_exact()
        self.assertEqual(self.uninstall_transactions(), [])

    def test_dkms_status_nonzero_with_matching_stdout_cannot_authenticate(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        installed_before = self.installed_package_state()

        # The status mock prints an exact record first, but exits nonzero.
        # Neither operation may use that output as current-kernel evidence.
        for action in ("install", "uninstall"):
            with self.subTest(action=action):
                rejected = self.invoke(
                    action, {"SWAPZ_FAKE_DKMS_STATUS_EXIT": "65"})
                self.assertNotEqual(rejected.returncode, 0)
                self.assertIn("artifact=current_kernel_dkms_registration",
                              rejected.stderr)
                self.assertIn("observed=probe_failed command_status=65",
                              rejected.stderr)
                self.assertEqual(self.installed_package_state(),
                                 installed_before)
                self.assertEqual(self.uninstall_transactions(), [])

    def test_missing_headers_signing_and_vermagic_refuse(self):
        self.headers_makefile.unlink()
        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("kernel headers", result.stderr)
        self.assert_absent()
        self.headers_makefile.write_text("all:\n\t@:\n")

        self.cert.unlink()
        result = self.invoke(
            "install", {"SWAPZ_FAKE_SECURE_BOOT": "enabled"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("signature verification", result.stderr)
        self.assert_absent()
        self.cert.write_text("certificate")

        efi_runtime = self.home / "efi-runtime-failed-probe"
        efi_runtime.mkdir()
        failed_state_probe = self.invoke(
            "install", {
                "SWAPZ_FAKE_SECURE_BOOT": "disabled",
                "SWAPZ_FAKE_SECURE_BOOT_STATUS": "61",
                "SWAPZ_TEST_EFI_RUNTIME_DIR": str(efi_runtime),
            })
        self.assertNotEqual(failed_state_probe.returncode, 0)
        self.assertIn("artifact=dm-swapz.ko phase=secure_boot_state",
                      failed_state_probe.stderr)
        self.assertIn(
            "expected=authoritative_enabled_or_disabled_state "
            "observed=probe_failed command_status=61",
            failed_state_probe.stderr,
        )
        self.assertIn("next=inspect_secure_boot_state_read_only",
                      failed_state_probe.stderr)
        self.assert_absent()

        ambiguous_state = self.invoke(
            "install", {"SWAPZ_FAKE_SECURE_BOOT": "ambiguous"})
        self.assertNotEqual(ambiguous_state.returncode, 0)
        self.assertIn("artifact=dm-swapz.ko phase=secure_boot_state",
                      ambiguous_state.stderr)
        self.assertIn(
            "observed=unrecognized_or_ambiguous_state command_status=0",
            ambiguous_state.stderr,
        )
        self.assert_absent()

        setup_mode = self.invoke(
            "install", {"SWAPZ_FAKE_SECURE_BOOT": "setup-mode"})
        self.assertEqual(setup_mode.returncode, 0, setup_mode.stderr)
        self.assertNotIn("cryptographic signature verified", setup_mode.stdout)
        self.assertEqual(self.invoke("uninstall").returncode, 0)

        result = self.invoke(
            "install", {
                "SWAPZ_FAKE_SECURE_BOOT": "enabled",
                "SWAPZ_FAKE_MOK_ENROLLED": "0",
            })
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not enrolled", result.stderr)
        self.assert_absent()

        # Matching signer metadata is deliberately insufficient. The synthetic
        # appended signature must also validate against the configured cert.
        self.write_synthetic_signed_module()
        result = self.invoke(
            "install", {
                "SWAPZ_FAKE_SECURE_BOOT": "enabled",
                "SWAPZ_FAKE_SIGNATURE_VALID": "0",
            })
        with self.subTest(phase="detached_signature"):
            self.assertNotEqual(
                result.returncode, 0,
                "phase=detached_signature producer_status=47 command_status=0")
            self.assertIn("not cryptographically valid", result.stderr)
            self.assertIn("artifact=dm-swapz.ko phase=detached_signature", result.stderr)
            self.assertIn("expected=valid_signature_from_enrolled_certificate", result.stderr)
            self.assertIn("next=inspect_qualified_module_signature_read_only", result.stderr)
            self.assertIn("kernel_acceptance=unproven", result.stderr)
            self.assertIn("phase=detached_signature", result.stderr)
            self.assertIn("command_status=47", result.stderr)
        self.assert_absent()

        result = self.invoke(
            "install", {"SWAPZ_FAKE_SECURE_BOOT": "enabled"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cryptographic signature verified", result.stdout)
        self.assertEqual(self.invoke("uninstall").returncode, 0)

        shim_validation_disabled = self.invoke(
            "install", {
                "SWAPZ_FAKE_SECURE_BOOT":
                    "enabled-shim-validation-disabled",
            })
        self.assertEqual(
            shim_validation_disabled.returncode, 0,
            shim_validation_disabled.stderr,
        )
        self.assertIn(
            "cryptographic signature verified",
            shim_validation_disabled.stdout,
        )
        self.assertEqual(self.invoke("uninstall").returncode, 0)

        result = self.invoke(
            "install", {"SWAPZ_FAKE_VERMAGIC": "other-kernel"})
        with self.subTest(phase="module_vermagic"):
            self.assertNotEqual(
                result.returncode, 0,
                "phase=module_vermagic producer_status=0 command_status=0")
            self.assertIn("does not match the running kernel", result.stderr)
            self.assertIn("artifact=qualified_dm-swapz.ko check=module_vermagic", result.stderr)
            self.assertIn("expected=running_kernel observed=foreign_kernel", result.stderr)
            self.assertIn("next=inspect_modinfo_vermagic_read_only", result.stderr)
            self.assertIn("phase=module_vermagic", result.stderr)
            self.assertIn("command_status=0", result.stderr)
        self.assert_absent()

    def test_mokutil_failure_is_non_efi_only_without_efi_runtime(self):
        unavailable = {
            "SWAPZ_FAKE_SECURE_BOOT": "efi-variables-unavailable",
            "SWAPZ_FAKE_SECURE_BOOT_STATUS": "1",
        }
        non_efi_runtime = self.home / "no-efi-runtime"
        self.assertFalse(non_efi_runtime.exists())
        non_efi = self.invoke(
            "install",
            {**unavailable,
             "SWAPZ_TEST_EFI_RUNTIME_DIR": str(non_efi_runtime)},
        )
        self.assertEqual(non_efi.returncode, 0, non_efi.stderr)
        self.assertNotIn("cryptographic signature verified", non_efi.stdout)
        self.assert_installed_exact()
        self.assertEqual(self.invoke("uninstall").returncode, 0)

        efi_runtime = self.home / "efi-runtime"
        efi_runtime.mkdir()
        efi = self.invoke(
            "install",
            {**unavailable,
             "SWAPZ_TEST_EFI_RUNTIME_DIR": str(efi_runtime)},
        )
        self.assertNotEqual(efi.returncode, 0)
        self.assertIn("artifact=dm-swapz.ko phase=secure_boot_state",
                      efi.stderr)
        self.assertIn(
            "expected=authoritative_enabled_or_disabled_state "
            "observed=probe_failed command_status=1",
            efi.stderr,
        )
        self.assert_absent()

    def test_modinfo_nonzero_with_matching_stdout_never_qualifies(self):
        # A failed producer cannot prove vermagic or module lookup from stdout.
        rejected_vermagic = self.invoke(
            "install", {"SWAPZ_FAKE_VERMAGIC_EXIT": "61"})
        self.assertNotEqual(rejected_vermagic.returncode, 0)
        self.assertIn("artifact=qualified_dm-swapz.ko check=module_vermagic",
                      rejected_vermagic.stderr)
        self.assertIn("observed=modinfo_probe_failed command_status=61",
                      rejected_vermagic.stderr)
        self.assert_absent()

        self.assertEqual(self.invoke("install").returncode, 0)
        failed_lookup = self.invoke(
            "install", {"SWAPZ_FAKE_MODULE_LOOKUP_EXIT": "62"})
        self.assertNotEqual(failed_lookup.returncode, 0)
        self.assertIn("existing package is partial, foreign, or modified",
                      failed_lookup.stderr)
        self.assertIn(
            "artifact=installed_dm-swapz.ko check=module_lookup "
            "expected=qualified_owned_current_kernel_image "
            "observed=probe_failed command_status=62",
            failed_lookup.stderr,
        )
        self.assertIn("next=inspect_modinfo_module_path_read_only",
                      failed_lookup.stderr)
        self.assertNotIn(str(self.home), failed_lookup.stderr)
        self.assert_installed_exact()

    def test_secure_boot_verifies_real_detached_cms_payload(self):
        openssl = shutil.which("openssl")
        self.assertIsNotNone(openssl)
        crypto_bin = self.home / "crypto-bin"
        crypto_bin.mkdir()
        mokutil = crypto_bin / "mokutil"
        mokutil.write_text(
            "#!/bin/sh\n"
            "set -eu\n"
            "if [ \"$#\" -eq 1 ] && [ \"$1\" = --sb-state ]; then\n"
            "  printf '%s\\n' 'SecureBoot enabled'\n"
            "  if [ \"${SWAPZ_TEST_MOK_REMOVE_AFTER_STATE:-0}\" = 1 ]; then\n"
            "    rm -f -- \"$0\"\n"
            "  fi\n"
            "  exit 0\n"
            "fi\n"
            "if [ \"$#\" -ne 3 ] || [ \"$1\" != --ignore-keyring ] ||\n"
            "   [ \"$2\" != --test-key ]; then exit 92; fi\n"
            "printf '%s\\n' \"${LC_ALL:-unset}|$1|$2|$3\" > \"$SWAPZ_TEST_MOK_LOG\"\n"
            "printf '%s\\n' \"$SWAPZ_TEST_MOK_STDOUT\"\n"
            "if [ -n \"$SWAPZ_TEST_MOK_STDERR\" ]; then\n"
            "  printf '%s\\n' \"$SWAPZ_TEST_MOK_STDERR\" >&2\n"
            "fi\n"
            "exit \"$SWAPZ_TEST_MOK_STATUS\"\n")
        mokutil.chmod(0o755)

        private_key = self.home / "crypto-test.key"
        certificate_pem = self.home / "crypto-test.pem"
        certificate_der = self.home / "crypto-test.der"
        payload = self.home / "crypto-module.payload"
        signature = self.home / "crypto-module.p7s"
        signed_module = self.home / "crypto-dm-swapz.ko"
        payload.write_bytes(b"exact swapz module payload for CMS verification\n")

        subprocess.run(
            [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-keyout", str(private_key), "-out", str(certificate_pem),
             "-subj", "/CN=swapz-package-test", "-days", "1"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(
            [openssl, "x509", "-in", str(certificate_pem), "-outform", "DER",
             "-out", str(certificate_der)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(
            [openssl, "cms", "-sign", "-binary", "-in", str(payload),
             "-signer", str(certificate_pem), "-inkey", str(private_key),
             "-outform", "DER", "-out", str(signature), "-nocerts", "-noattr",
             "-md", "sha512"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        signature_bytes = signature.read_bytes()
        signature_header = bytes((0, 0, 2, 0, 0, 0, 0, 0))
        signature_header += len(signature_bytes).to_bytes(4, "big")
        module_signature_marker = b"~Module signature appended~\n"
        signed_module.write_bytes(
            payload.read_bytes() + signature_bytes + signature_header +
            module_signature_marker)
        canonical_signed_module = signed_module.read_bytes()

        verify_env = dict(
            os.environ,
            PATH=str(crypto_bin) + os.pathsep + os.path.dirname(openssl) +
                 os.pathsep + "/usr/bin:/bin",
            SWAPZ_SIGN_TEST_ROOT=str(self.home),
            SWAPZ_MOK_CERT=str(certificate_der),
            SWAPZ_TEST_MOK_LOG=str(self.home / "mokutil-call.log"),
            SWAPZ_TEST_MOK_STATUS="1",
            SWAPZ_TEST_MOK_STDOUT=(
                f"{certificate_der} is already enrolled"),
            SWAPZ_TEST_MOK_STDERR="",
        )
        verified_owner = (signed_module.stat().st_uid,
                          signed_module.stat().st_gid)
        verified = subprocess.run(
            ["bash", str(self.repo_root / "packaging/sign-module.sh"),
             "--verify", str(signed_module)],
            cwd=ROOT, env=verify_env, capture_output=True, text=True)
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual((signed_module.stat().st_uid,
                          signed_module.stat().st_gid), verified_owner)
        self.assertIn("cryptographic signature verified", verified.stdout)
        self.assertEqual(
            (self.home / "mokutil-call.log").read_text().strip(),
            f"C|--ignore-keyring|--test-key|{certificate_der}")
        # Detached CMS verification is not proof that the running kernel will
        # accept a module under its active Secure Boot policy.
        self.assertIn("kernel acceptance is not claimed", verified.stdout)

        # Cleanup failures must refuse an otherwise valid signature, and
        # must not replace an earlier cryptographic verification failure.
        # Use the fixed path the script runs with. An rm wrapper on the
        # caller's PATH would find this mock again and loop.
        real_rm = shutil.which("rm", path="/usr/bin:/bin")
        self.assertIsNotNone(real_rm)
        cleanup_rm = crypto_bin / "rm"
        cleanup_rm.write_text(
            "#!/bin/sh\n"
            f'"{real_rm}" "$@"\n'
            "command_status=$?\n"
            'if [ "${SWAPZ_TEST_FAIL_SIGNATURE_CLEANUP:-0}" = 1 ] &&\n'
            '   [ "$#" -eq 3 ] && [ "$1" = -rf ] && [ "$2" = -- ]; then\n'
            "  exit 76\n"
            "fi\n"
            'exit "$command_status"\n')
        cleanup_rm.chmod(0o755)
        cleanup_env = dict(verify_env, SWAPZ_TEST_FAIL_SIGNATURE_CLEANUP="1")
        cleanup_only = subprocess.run(
            ["bash", str(self.repo_root / "packaging/sign-module.sh"),
             "--verify", str(signed_module)],
            cwd=ROOT, env=cleanup_env, capture_output=True, text=True)
        self.assertEqual(cleanup_only.returncode, 2, cleanup_only.stderr)
        self.assertIn("phase=temporary_cleanup", cleanup_only.stderr)
        self.assertIn("command_status=76", cleanup_only.stderr)
        self.assertNotIn("cryptographic signature verified", cleanup_only.stdout)
        self.assertNotIn(str(private_key), cleanup_only.stderr)

        cleanup_tampered_module = bytearray(canonical_signed_module)
        cleanup_tampered_module[0] ^= 1
        signed_module.write_bytes(cleanup_tampered_module)
        verify_and_cleanup_failed = subprocess.run(
            ["bash", str(self.repo_root / "packaging/sign-module.sh"),
             "--verify", str(signed_module)],
            cwd=ROOT, env=cleanup_env, capture_output=True, text=True)
        self.assertEqual(verify_and_cleanup_failed.returncode, 2)
        self.assertIn("phase=detached_signature",
                      verify_and_cleanup_failed.stderr)
        self.assertIn("not cryptographically valid",
                      verify_and_cleanup_failed.stderr)
        self.assertIn("phase=temporary_cleanup",
                      verify_and_cleanup_failed.stderr)
        self.assertIn("command_status=76 primary_phase=detached_signature",
                      verify_and_cleanup_failed.stderr)
        self.assertRegex(verify_and_cleanup_failed.stderr,
                         r"primary_command_status=[1-9][0-9]*")
        self.assertNotIn(str(private_key), verify_and_cleanup_failed.stderr)
        signed_module.write_bytes(canonical_signed_module)

        signed_module.write_bytes(payload.read_bytes())
        unsigned_cleanup_failed = subprocess.run(
            ["bash", str(self.repo_root / "packaging/sign-module.sh"),
             "--verify", str(signed_module)],
            cwd=ROOT, env=cleanup_env, capture_output=True, text=True)
        self.assertEqual(unsigned_cleanup_failed.returncode, 2)
        self.assertIn("qualified module is unsigned",
                      unsigned_cleanup_failed.stderr)
        self.assertIn("phase=detached_signature",
                      unsigned_cleanup_failed.stderr)
        self.assertIn("command_status=10",
                      unsigned_cleanup_failed.stderr)
        self.assertIn("phase=temporary_cleanup",
                      unsigned_cleanup_failed.stderr)
        self.assertIn(
            "command_status=76 primary_phase=detached_signature "
            "primary_command_status=10",
            unsigned_cleanup_failed.stderr)
        self.assertNotIn(str(private_key), unsigned_cleanup_failed.stderr)

        signed_module.write_bytes(payload.read_bytes())
        unsigned = subprocess.run(
            ["bash", str(self.repo_root / "packaging/sign-module.sh"),
             "--verify", str(signed_module)],
            cwd=ROOT, env=verify_env, capture_output=True, text=True)
        with self.subTest(phase="detached_signature", case="unsigned"):
            self.assertEqual(
                unsigned.returncode, 2,
                "phase=detached_signature command_status="
                f"{unsigned.returncode} unsigned module was accepted")
            self.assertIn("qualified module is unsigned", unsigned.stderr)
            self.assertIn("phase=detached_signature", unsigned.stderr)
        signed_module.write_bytes(canonical_signed_module)

        header_offset = (
            len(canonical_signed_module) - len(module_signature_marker) - 12)
        malformed_header_fields = (
            ("algo", 0), ("hash", 1), ("id_type", 2),
            ("signer_len", 3), ("key_id_len", 4),
            ("pad0", 5), ("pad1", 6), ("pad2", 7),
        )
        for field_name, field_offset in malformed_header_fields:
            with self.subTest(
                    phase="detached_signature", field=field_name):
                malformed_module = bytearray(canonical_signed_module)
                malformed_module[header_offset + field_offset] = (
                    3 if field_name == "id_type" else 1)
                signed_module.write_bytes(malformed_module)
                malformed_result = subprocess.run(
                    ["bash", str(self.repo_root / "packaging/sign-module.sh"),
                     "--verify", str(signed_module)],
                    cwd=ROOT, env=verify_env,
                    capture_output=True, text=True)
                self.assertEqual(
                    malformed_result.returncode, 2,
                    "phase=detached_signature field="
                    f"{field_name} command_status="
                    f"{malformed_result.returncode} kernel-malformed "
                    "module signature metadata was accepted")
                self.assertIn(
                    "malformed signing metadata", malformed_result.stderr)
                self.assertIn(
                    "phase=detached_signature", malformed_result.stderr)
        signed_module.write_bytes(canonical_signed_module)

        # Linux rejects sig_len equal to all bytes before the trailer. Build a
        # real CMS signature over an empty payload so a verifier using only an
        # underflow check would otherwise accept this exact boundary.
        empty_payload = self.home / "empty-module.payload"
        empty_signature = self.home / "empty-module.p7s"
        empty_payload.write_bytes(b"")
        subprocess.run(
            [openssl, "cms", "-sign", "-binary", "-in", str(empty_payload),
             "-signer", str(certificate_pem), "-inkey", str(private_key),
             "-outform", "DER", "-out", str(empty_signature), "-nocerts",
             "-noattr", "-md", "sha512"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        empty_signature_bytes = empty_signature.read_bytes()
        boundary_header = bytes((0, 0, 2, 0, 0, 0, 0, 0))
        boundary_header += len(empty_signature_bytes).to_bytes(4, "big")
        signed_module.write_bytes(
            empty_signature_bytes + boundary_header + module_signature_marker)
        boundary_result = subprocess.run(
            ["bash", str(self.repo_root / "packaging/sign-module.sh"),
             "--verify", str(signed_module)],
            cwd=ROOT, env=verify_env, capture_output=True, text=True)
        with self.subTest(
                phase="detached_signature", case="signature_length_boundary"):
            self.assertEqual(boundary_result.returncode, 2)
            self.assertIn(
                "malformed signing metadata", boundary_result.stderr)
            self.assertIn("phase=detached_signature", boundary_result.stderr)
            self.assertIn("command_status=11", boundary_result.stderr)
        signed_module.write_bytes(canonical_signed_module)

        # kmodsign may replace the output inode while running through sudo.
        # The Makefile must still be able to chmod the built artifact, both
        # after a new signature and on a later already-signed build.
        stat_mock = crypto_bin / "stat"
        stat_mock.write_text(
            "#!/bin/sh\n"
            "if [ \"$#\" -eq 4 ] && [ \"$1\" = -c ] &&\n"
            "   [ \"$2\" = '%u:%g' ] && [ \"$3\" = -- ] &&\n"
            "   [ \"$4\" = \"$SWAPZ_TEST_OWNER_MODULE\" ]; then\n"
            "  if [ -f \"$SWAPZ_TEST_CHOWN_DONE\" ]; then\n"
            "    printf '%s\\n' \"$SWAPZ_TEST_RESTORED_OWNER\"\n"
            "  else\n"
            "    printf '%s\\n' '0:0'\n"
            "  fi\n"
            "  exit 0\n"
            "fi\n"
            "exec \"$SWAPZ_TEST_REAL_STAT\" \"$@\"\n")
        stat_mock.chmod(0o755)
        sudo_mock = crypto_bin / "sudo"
        sudo_mock.write_text(
            "#!/bin/sh\n"
            "[ \"${1:-}\" = -n ] && shift\n"
            "printf '%s\\n' \"$*\" >> \"$SWAPZ_TEST_SUDO_LOG\"\n"
            "if [ \"${1:-}\" = chown ]; then\n"
            "  [ \"$#\" -eq 4 ] && [ \"$2\" = -- ] &&\n"
            "    [ \"$3\" = \"$SWAPZ_TEST_RESTORED_OWNER\" ] &&\n"
            "    [ \"$4\" = \"$SWAPZ_TEST_OWNER_MODULE\" ] || exit 95\n"
            "  status=\"${SWAPZ_TEST_CHOWN_STATUS:-0}\"\n"
            "  [ \"$status\" -eq 0 ] || exit \"$status\"\n"
            "  # Mode 000 models a root-owned 0600 inode from the nonroot\n"
            "  # fixture's perspective. Successful chown restores equivalent\n"
            "  # owner access without relaxing production file modes.\n"
            "  chmod 0600 -- \"$SWAPZ_TEST_OWNER_MODULE\" || exit 94\n"
            "  : > \"$SWAPZ_TEST_CHOWN_DONE\"\n"
            "  exit 0\n"
            "fi\n"
            "exec \"$@\"\n")
        sudo_mock.chmod(0o755)
        kmodsign_mock = crypto_bin / "kmodsign"
        kmodsign_mock.write_text(
            "#!/bin/sh\n"
            "[ \"$#\" -eq 4 ] && [ \"$1\" = sha512 ] || exit 96\n"
            "printf '%s\\n' called >> \"$SWAPZ_TEST_KMODSIGN_LOG\"\n"
            "status=\"${SWAPZ_TEST_KMODSIGN_STATUS:-0}\"\n"
            "restrict=\"${SWAPZ_TEST_KMODSIGN_RESTRICT_OUTPUT:-0}\"\n"
            "if [ \"$status\" -ne 0 ]; then\n"
            "  if [ \"$restrict\" = 1 ]; then\n"
            "    rm -f -- \"$SWAPZ_TEST_CHOWN_DONE\"\n"
            "    chmod 000 -- \"$4\"\n"
            "  fi\n"
            "  printf '%s\\n' \"$SWAPZ_TEST_KMODSIGN_PRIVATE_DIAGNOSTIC\" >&2\n"
            "  exit \"$status\"\n"
            "fi\n"
            "cp -- \"$SWAPZ_TEST_SIGNED_TEMPLATE\" \"$4\"\n"
            "if [ \"$restrict\" = 1 ]; then\n"
            "  rm -f -- \"$SWAPZ_TEST_CHOWN_DONE\"\n"
            "  chmod 000 -- \"$4\"\n"
            "fi\n")
        kmodsign_mock.chmod(0o755)

        unsigned_build_module = self.home / "unsigned-build-module.ko"
        unsigned_build_module.write_bytes(payload.read_bytes())
        chown_done = self.home / "module-chown-done"
        sudo_log = self.home / "sudo-command.log"
        kmodsign_log = self.home / "kmodsign-command.log"
        restored_owner = f"{os.getuid()}:{os.getgid()}"
        real_stat = shutil.which("stat")
        self.assertIsNotNone(real_stat)
        sign_env = dict(
            verify_env,
            PATH=(str(crypto_bin) + os.pathsep + os.path.dirname(openssl) +
                  os.pathsep + "/usr/bin:/bin"),
            SWAPZ_MOK_PRIVATE_KEY=str(private_key),
            SWAPZ_SIGN_NONINTERACTIVE="1",
            SWAPZ_TEST_OWNER_MODULE=str(unsigned_build_module),
            SWAPZ_TEST_REAL_STAT=real_stat,
            SWAPZ_TEST_RESTORED_OWNER=restored_owner,
            SWAPZ_TEST_CHOWN_DONE=str(chown_done),
            SWAPZ_TEST_SUDO_LOG=str(sudo_log),
            SWAPZ_TEST_KMODSIGN_LOG=str(kmodsign_log),
            SWAPZ_TEST_SIGNED_TEMPLATE=str(signed_module),
            SWAPZ_TEST_KMODSIGN_RESTRICT_OUTPUT="1",
            SWAPZ_TEST_CHOWN_STATUS="0",
        )
        chown_done.touch()
        private_key.chmod(0)
        try:
            signed = subprocess.run(
                ["bash", str(self.repo_root / "packaging/sign-module.sh"),
                 str(unsigned_build_module)],
                cwd=ROOT, env=sign_env, capture_output=True, text=True)
        finally:
            private_key.chmod(0o600)
        self.assertEqual(signed.returncode, 0, signed.stderr)
        self.assertIn("signed dm-swapz.ko", signed.stdout)
        self.assertEqual(unsigned_build_module.read_bytes(),
                         signed_module.read_bytes())
        self.assertIn(f"chown -- {restored_owner} {unsigned_build_module}",
                      sudo_log.read_text())
        self.assertEqual(kmodsign_log.read_text().splitlines(), ["called"])

        # A valid signature is a no-op for signing, but a root-owned mode-0600
        # artifact left by an interrupted earlier build must regain build-user
        # access before the helper performs unprivileged CMS verification.
        chown_done.unlink()
        unsigned_build_module.chmod(0)
        with self.assertRaises(PermissionError):
            unsigned_build_module.read_bytes()
        sudo_log.write_text("")
        already_signed = subprocess.run(
            ["bash", str(self.repo_root / "packaging/sign-module.sh"),
             str(unsigned_build_module)],
            cwd=ROOT, env=sign_env, capture_output=True, text=True)
        self.assertEqual(already_signed.returncode, 0, already_signed.stderr)
        self.assertIn("already has a cryptographically valid signature",
                      already_signed.stdout)
        self.assertIn(f"chown -- {restored_owner} {unsigned_build_module}",
                      sudo_log.read_text())
        self.assertEqual(kmodsign_log.read_text().splitlines(), ["called"])

        failed_build_module = self.home / "failed-signature-module.ko"
        failed_build_module.write_bytes(payload.read_bytes())
        chown_done.touch()
        private_diagnostic_sentinel = "PRIVATE_KEY_PATH_SENTINEL"
        failed_sign_env = dict(
            sign_env, SWAPZ_TEST_KMODSIGN_STATUS="73",
            SWAPZ_TEST_OWNER_MODULE=str(failed_build_module),
            SWAPZ_TEST_KMODSIGN_PRIVATE_DIAGNOSTIC=(
                private_diagnostic_sentinel))
        signature_generation_failed = subprocess.run(
            ["bash", str(self.repo_root / "packaging/sign-module.sh"),
             str(failed_build_module)],
            cwd=ROOT, env=failed_sign_env,
            capture_output=True, text=True)
        self.assertEqual(
            signature_generation_failed.returncode, 2,
            "phase=signature_generation producer_status=73 command_status="
            f"{signature_generation_failed.returncode}")
        self.assertEqual(failed_build_module.read_bytes(), payload.read_bytes())
        self.assertEqual(stat.S_IMODE(failed_build_module.stat().st_mode),
                         0o600)
        self.assertEqual(
            kmodsign_log.read_text().splitlines(), ["called", "called"])
        self.assertIn("kmodsign failed", signature_generation_failed.stderr)
        with self.subTest(
                phase="signature_generation", diagnostic="private_material"):
            self.assertNotIn(
                private_diagnostic_sentinel,
                signature_generation_failed.stderr)
            self.assertNotIn(str(private_key),
                             signature_generation_failed.stderr)
        with self.subTest(phase="signature_generation"):
            self.assertIn(
                "phase=signature_generation",
                signature_generation_failed.stderr)
            self.assertIn(
                "command_status=73", signature_generation_failed.stderr)

        # Ownership cleanup is secondary to a signer failure. If both fail,
        # retain the signer status as the first cause and report cleanup
        # separately without exposing signer diagnostics.
        cleanup_failed_module = self.home / "cleanup-failed-signature-module.ko"
        cleanup_failed_module.write_bytes(payload.read_bytes())
        chown_done.touch()
        cleanup_failed_env = dict(
            failed_sign_env,
            SWAPZ_TEST_OWNER_MODULE=str(cleanup_failed_module),
            SWAPZ_TEST_CHOWN_STATUS="74",
        )
        cleanup_failed = subprocess.run(
            ["bash", str(self.repo_root / "packaging/sign-module.sh"),
             str(cleanup_failed_module)],
            cwd=ROOT, env=cleanup_failed_env,
            capture_output=True, text=True)
        self.assertEqual(cleanup_failed.returncode, 2)
        self.assertIn("phase=signature_generation", cleanup_failed.stderr)
        self.assertIn("command_status=73", cleanup_failed.stderr)
        self.assertIn(
            "check=build_module_ownership_restore", cleanup_failed.stderr)
        self.assertIn(
            "command_status=74 primary_phase=signature_generation "
            "primary_command_status=73",
            cleanup_failed.stderr)
        self.assertNotIn(private_diagnostic_sentinel, cleanup_failed.stderr)
        self.assertNotIn(str(private_key), cleanup_failed.stderr)
        cleanup_failed_module.chmod(0o600)
        self.assertEqual(cleanup_failed_module.read_bytes(),
                         payload.read_bytes())

        def verify_with_mokutil(*, cert=certificate_der, status="1",
                                stdout=None, stderr="", path=crypto_bin,
                                isolated_path=False, extra_env=None):
            environment = dict(
                verify_env,
                PATH=(str(path) if isolated_path else
                      str(path) + os.pathsep + os.path.dirname(openssl) +
                      os.pathsep + "/usr/bin:/bin"),
                SWAPZ_MOK_CERT=str(cert),
                SWAPZ_TEST_MOK_STATUS=status,
                SWAPZ_TEST_MOK_STDOUT=(
                    f"{cert} is already enrolled" if stdout is None
                    else stdout),
                SWAPZ_TEST_MOK_STDERR=stderr,
            )
            if extra_env:
                environment.update(extra_env)
            return subprocess.run(
                ["bash", str(self.repo_root / "packaging/sign-module.sh"),
                 "--verify", str(signed_module)],
                cwd=ROOT, env=environment, capture_output=True, text=True)

        not_enrolled = verify_with_mokutil(
            status="0", stdout=f"{certificate_der} is not enrolled")
        self.assertEqual(
            not_enrolled.returncode, 2,
            "phase=certificate_enrollment producer_status=0 command_status="
            f"{not_enrolled.returncode}")
        self.assertIn("not enrolled or enrollment could not be verified",
                      not_enrolled.stderr)
        with self.subTest(phase="certificate_enrollment"):
            self.assertIn(
                "phase=certificate_enrollment", not_enrolled.stderr)
            self.assertIn("command_status=0", not_enrolled.stderr)

        silent_success = verify_with_mokutil(status="0", stdout="")
        self.assertEqual(silent_success.returncode, 2)

        wrong_path = verify_with_mokutil(
            stdout=f"{self.home / 'different.der'} is already enrolled")
        self.assertEqual(wrong_path.returncode, 2)

        ambiguous = verify_with_mokutil(
            stdout=f"{certificate_der} is already enrolled\nwarning")
        self.assertEqual(ambiguous.returncode, 2)

        extra_error = verify_with_mokutil(
            stderr="mokutil: EFI variable access failed")
        self.assertEqual(extra_error.returncode, 2)

        permission_denied = verify_with_mokutil(
            stdout="Failed to read MokListRT: Permission denied")
        self.assertEqual(permission_denied.returncode, 2)

        localized = verify_with_mokutil(
            stdout=f"{certificate_der} ist bereits eingeschrieben",
            extra_env={"LANG": "de_DE.UTF-8"})
        self.assertEqual(localized.returncode, 2)
        self.assertEqual(
            (self.home / "mokutil-call.log").read_text().split("|", 1)[0],
            "C")

        modern_positive_status = verify_with_mokutil(status="0")
        self.assertEqual(
            modern_positive_status.returncode, 0,
            modern_positive_status.stderr,
        )
        self.assertIn(
            "cryptographic signature verified",
            modern_positive_status.stdout,
        )

        modern_not_enrolled = verify_with_mokutil(
            status="1", stdout=f"{certificate_der} is not enrolled")
        self.assertEqual(modern_not_enrolled.returncode, 2)
        self.assertIn("phase=certificate_enrollment",
                      modern_not_enrolled.stderr)
        self.assertIn("command_status=1", modern_not_enrolled.stderr)

        unexpected_positive_status = verify_with_mokutil(
            status="2", stdout=f"{certificate_der} is already enrolled")
        self.assertEqual(unexpected_positive_status.returncode, 2)
        self.assertIn("phase=certificate_enrollment",
                      unexpected_positive_status.stderr)
        self.assertIn("command_status=2", unexpected_positive_status.stderr)

        # The affirmative enrollment response is not a signature check: a
        # different valid certificate cannot verify this module's CMS bytes.
        wrong_key = self.home / "wrong-certificate.key"
        wrong_pem = self.home / "wrong-certificate.pem"
        wrong_der = self.home / "wrong-certificate.der"
        subprocess.run(
            [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-keyout", str(wrong_key), "-out", str(wrong_pem),
             "-subj", "/CN=swapz-package-wrong-mok-test", "-days", "1"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(
            [openssl, "x509", "-in", str(wrong_pem), "-outform", "DER",
             "-out", str(wrong_der)], check=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wrong_signature_cert = verify_with_mokutil(cert=wrong_der)
        self.assertEqual(wrong_signature_cert.returncode, 2)
        self.assertIn("not cryptographically valid",
                      wrong_signature_cert.stderr)

        malformed_cert = self.home / "malformed-certificate.der"
        malformed_cert.write_bytes(b"not a DER X.509 certificate")
        malformed = verify_with_mokutil(cert=malformed_cert)
        self.assertEqual(malformed.returncode, 2)
        self.assertNotIn("cryptographic signature verified", malformed.stdout)
        self.assertIn("phase=detached_signature", malformed.stderr)

        missing_bin = self.home / "missing-mokutil-bin"
        missing_bin.mkdir()
        for command in (
                "bash", "id", "realpath", "openssl", "python3", "mktemp", "rm"):
            command_path = shutil.which(command)
            self.assertIsNotNone(command_path, command)
            (missing_bin / command).symlink_to(command_path)
        missing_mokutil = missing_bin / "mokutil"
        missing_mokutil.write_text(
            "#!/bin/sh\n"
            "if [ \"$#\" -eq 1 ] && [ \"$1\" = --sb-state ]; then\n"
            "  printf '%s\\n' 'SecureBoot enabled'\n"
            "  rm -f -- \"$0\"\n"
            "  exit 0\n"
            "fi\n"
            "exit 93\n")
        missing_mokutil.chmod(0o755)
        missing = verify_with_mokutil(
            path=missing_bin, isolated_path=True)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("mokutil is required to verify MOK enrollment",
                      missing.stderr)
        self.assertIn("phase=certificate_enrollment", missing.stderr)
        self.assertIn("command_status=127", missing.stderr)

        if os.geteuid() != 0:
            inaccessible_cert = self.home / "inaccessible-certificate.der"
            inaccessible_cert.write_bytes(certificate_der.read_bytes())
            inaccessible_cert.chmod(0)
            try:
                inaccessible = verify_with_mokutil(cert=inaccessible_cert)
            finally:
                inaccessible_cert.chmod(0o600)
            self.assertEqual(inaccessible.returncode, 2)
            self.assertIn(
                "MOK certificate is unavailable for signature verification",
                inaccessible.stderr)

            protected_bin = self.home / "protected-mok-bin"
            protected_bin.mkdir()
            for command in (
                    "bash", "id", "realpath", "openssl", "python3",
                    "mktemp", "rm"):
                command_path = shutil.which(command)
                self.assertIsNotNone(command_path, command)
                (protected_bin / command).symlink_to(command_path)
            (protected_bin / "mokutil").symlink_to(crypto_bin / "mokutil")
            (protected_bin / "kmodsign").write_text(
                "#!/bin/sh\nexit 94\n")
            (protected_bin / "kmodsign").chmod(0o755)
            (protected_bin / "sudo").write_text(
                "#!/bin/sh\nprintf '%s\\n' 'sudo: a password is required' >&2\n"
                "exit 1\n")
            (protected_bin / "sudo").chmod(0o755)
            inaccessible_cert.chmod(0)
            try:
                denied_env = dict(
                    verify_env,
                    PATH=str(protected_bin) + os.pathsep + "/usr/bin:/bin",
                    SWAPZ_MOK_CERT=str(inaccessible_cert),
                    SWAPZ_MOK_PRIVATE_KEY=str(
                        self.home / "inaccessible-private-key"),
                )
                denied = subprocess.run(
                    ["bash", str(self.repo_root / "packaging/sign-module.sh"),
                     str(signed_module)],
                    cwd=ROOT, env=denied_env,
                    capture_output=True, text=True)
            finally:
                inaccessible_cert.chmod(0o600)
            self.assertEqual(denied.returncode, 2)
            self.assertIn(
                "MOK certificate is missing, unsafe, or sudo authorization is unavailable",
                denied.stderr)

        tampered = bytearray(signed_module.read_bytes())
        tampered[0] ^= 1
        signed_module.write_bytes(tampered)
        rejected = subprocess.run(
            ["bash", str(self.repo_root / "packaging/sign-module.sh"),
             "--verify", str(signed_module)],
            cwd=ROOT, env=verify_env, capture_output=True, text=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("not cryptographically valid", rejected.stderr)

        # An embedded foreign signer certificate must not be treated as the
        # configured enrolled MOK merely because OpenSSL can validate it.
        foreign_key = self.home / "foreign-test.key"
        foreign_certificate = self.home / "foreign-test.pem"
        foreign_signature = self.home / "foreign-module.p7s"
        subprocess.run(
            [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-keyout", str(foreign_key), "-out", str(foreign_certificate),
             "-subj", "/CN=foreign-unenrolled-test", "-days", "1"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(
            [openssl, "cms", "-sign", "-binary", "-in", str(payload),
             "-signer", str(foreign_certificate), "-inkey", str(foreign_key),
             "-outform", "DER", "-out", str(foreign_signature),
             "-noattr", "-md", "sha512"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        foreign_bytes = foreign_signature.read_bytes()
        foreign_header = bytes((0, 0, 2, 0, 0, 0, 0, 0))
        foreign_header += len(foreign_bytes).to_bytes(4, "big")
        signed_module.write_bytes(
            payload.read_bytes() + foreign_bytes + foreign_header +
            b"~Module signature appended~\n")
        foreign_result = subprocess.run(
            ["bash", str(self.repo_root / "packaging/sign-module.sh"),
             "--verify", str(signed_module)],
            cwd=ROOT, env=verify_env, capture_output=True, text=True)
        self.assertEqual(foreign_result.returncode, 2, foreign_result.stdout)
        self.assertIn("not cryptographically valid", foreign_result.stderr)

    def test_kernel_upgrade_requires_new_qualified_module(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        old_module = self.installed_module.read_bytes()
        next_release = self.kernel_release + "-next"
        next_headers = (
            self.home / "lib/modules" / next_release / "build")
        next_headers.mkdir(parents=True)
        (next_headers / "Makefile").write_text("all:\n\t@:\n")
        report = json.loads(self.report.read_text())
        report["kernel_release"] = next_release
        self.report.write_text(json.dumps(report, sort_keys=True) + "\n")
        self.report.chmod(0o600)
        result = self.invoke(
            "install", {"SWAPZ_TEST_KERNEL_RELEASE": next_release})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match the running kernel", result.stderr)
        self.assertEqual(self.installed_module.read_bytes(), old_module)
        self.assertFalse(
            (self.home / "lib/modules" / next_release /
             "updates/dkms/dm-swapz.ko").exists())

        # Even a module built for the new kernel cannot replace a package
        # owned by the old one. The refusal must say how to proceed.
        upgraded = {"SWAPZ_TEST_KERNEL_RELEASE": next_release,
                    "SWAPZ_FAKE_VERMAGIC": next_release}
        result = self.invoke("install", upgraded)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"installed package belongs to kernel "
                      f"{self.kernel_release}, not the running {next_release}; "
                      "run make uninstall", result.stderr)
        self.assertEqual(self.installed_module.read_bytes(), old_module)

    def test_uninstall_after_kernel_upgrade_removes_the_owning_kernel(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        next_release = self.kernel_release + "-next"
        (self.home / "lib/modules" / next_release).mkdir(parents=True)
        upgraded = {"SWAPZ_TEST_KERNEL_RELEASE": next_release}
        depmod_kernels = Path(str(self.dkms_log) + ".depmod-kernels")
        depmod_kernels.unlink()

        # Ownership checks still apply to the kernel that owns the package.
        genuine = self.installed_module.read_bytes()
        self.installed_module.write_bytes(b"tampered\n")
        refused = self.invoke("uninstall", upgraded)
        self.assertNotEqual(refused.returncode, 0)
        self.assertTrue((self.prefix / "sbin/swapzctl").exists())
        self.installed_module.write_bytes(genuine)

        # A failure midway restores the package for its own kernel.
        interrupted = self.invoke(
            "uninstall", {**upgraded, "SWAPZ_FAKE_FAIL_AT": "remove"})
        self.assertNotEqual(interrupted.returncode, 0)
        self.assertEqual(self.installed_module.read_bytes(), genuine)
        self.assertTrue((self.prefix / "sbin/swapzctl").exists())

        removed = self.invoke("uninstall", upgraded)
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertIn(f"installed for kernel {self.kernel_release} "
                      f"(running {next_release})", removed.stdout)
        self.assertEqual(set(depmod_kernels.read_text().split()),
                         {self.kernel_release})
        self.assert_absent()

    def test_uninstall_refuses_when_the_owning_kernel_is_gone(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        next_release = self.kernel_release + "-next"
        owning = self.home / "lib/modules" / self.kernel_release
        (self.home / "lib/modules" / next_release).mkdir(parents=True)
        owning.rename(self.home / "removed-kernel")
        refused = self.invoke(
            "uninstall", {"SWAPZ_TEST_KERNEL_RELEASE": next_release})
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("whose module directory is missing", refused.stderr)
        self.assertTrue((self.prefix / "sbin/swapzctl").exists())

    def test_production_transaction_storage_is_private(self):
        content = SCRIPT.read_text()
        self.assertIn(
            'transaction_parent="/var/lib/swapz-package-transactions"',
            content)
        self.assertNotIn('transaction_parent="/var/tmp"', content)

    def test_runtime_health_dependencies_are_admitted_before_install(self):
        content = SCRIPT.read_text()
        required = (
            "timeout", "lsblk", "dmsetup", "journalctl", "blkid",
            "tr", "cut", "dirname", "sleep", "cat",
        )
        required_line = next(
            line for line in content.splitlines()
            if line.startswith("for required_command in "))
        for command in required:
            with self.subTest(command=command):
                self.assertIn(f" {command}", required_line)

    def test_unexpected_paths_and_symlinks_refuse(self):
        for prefix in ("/", "/tmp/../wrong", "/usr/local"):
            result = subprocess.run(
                ["bash", str(self.script), "install", prefix],
                cwd=self.repo_root, env=self.env, capture_output=True,
                text=True)
            self.assertNotEqual(result.returncode, 0)
        outside = self.home.parent / "outside-module.ko"
        outside.write_bytes(b"outside")
        result = self.invoke(
            "install", {"SWAPZ_TEST_MODULE_ARTIFACT": str(outside)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("outside package sandbox", result.stderr)
        target = self.home / "foreign"
        target.mkdir()
        lib = self.prefix / "lib"
        lib.parent.mkdir(parents=True, exist_ok=True)
        lib.symlink_to(target, target_is_directory=True)
        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("symlinked package destination", result.stderr)

    def test_foreign_module_writable_destination_and_tool_symlink_refuse(self):
        self.installed_module.parent.mkdir(parents=True, exist_ok=True)
        self.installed_module.write_bytes(b"foreign-module\n")
        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("partial, foreign, or modified", result.stderr)
        self.assertEqual(
            self.installed_module.read_bytes(), b"foreign-module\n")
        self.installed_module.unlink()

        self.prefix.mkdir(parents=True, exist_ok=True)
        self.prefix.chmod(0o777)
        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("writable package destination directory", result.stderr)
        self.assertNotIn(str(self.home), result.stderr)
        self.prefix.chmod(0o755)

        dkms = self.bin / "dkms"
        real_dkms = self.bin / "dkms.real"
        dkms.rename(real_dkms)
        dkms.symlink_to(real_dkms.name)
        try:
            result = self.invoke("install")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("no trusted DKMS executable", result.stderr)
        finally:
            dkms.unlink()
            real_dkms.rename(dkms)

    def test_partial_failure_and_digest_tamper_roll_back(self):
        result = self.invoke(
            "install", {
                "SWAPZ_FAKE_FAIL_AT": "build",
                "SWAPZ_FAKE_DKMS_BUILD_DIAGNOSTIC": "1",
            })
        self.assertEqual(result.returncode, 44, result.stderr)
        self.assertIn(
            "SWAPZ_PACKAGE_DIAGNOSTIC phase=building-dkms "
            "check=module_build expected=success observed=failed "
            "command_status=44 log=package-diagnostics/"
            "dkms-build.latest.log retained=private",
            result.stderr)
        self.assertNotIn(str(self.home), result.stderr)
        self.assertIn("rollback", result.stderr)
        diagnostic = (
            self.home / "package-diagnostics/dkms-build.latest.log")
        # The coordinator reads any entry here as an unfinished install, so a
        # completed rollback must leave nothing behind, retained logs included.
        self.assertEqual(list((self.home / "transactions").iterdir()), [])
        self.assertEqual(
            stat.S_IMODE(diagnostic.parent.stat().st_mode), 0o700)
        self.assertTrue(diagnostic.is_file())
        self.assertEqual(stat.S_IMODE(diagnostic.stat().st_mode), 0o600)
        self.assertLessEqual(diagnostic.stat().st_size, 524_500)
        diagnostic_text = diagnostic.read_text()
        self.assertIn("synthetic dkms build command failure", diagnostic_text)
        self.assertIn("make: *** No targets. Stop.", diagnostic_text)
        self.assert_absent()
        self.fail_marker.unlink(missing_ok=True)

        oversized = self.invoke(
            "install", {
                "SWAPZ_FAKE_FAIL_AT": "build",
                "SWAPZ_FAKE_DKMS_BUILD_DIAGNOSTIC": "oversized",
            })
        self.assertEqual(oversized.returncode, 44, oversized.stderr)
        self.assertNotIn(str(self.home), oversized.stderr)
        bounded_log = diagnostic.read_bytes()
        self.assertLessEqual(len(bounded_log), 524_500)
        self.assertIn(b"FIRST_COMPILER_FAILURE", bounded_log)
        self.assertIn(b"LAST_COMPILER_FAILURE", bounded_log)
        self.assertIn(b"log truncated", bounded_log)
        self.assertEqual(stat.S_IMODE(diagnostic.stat().st_mode), 0o600)
        self.assert_absent()
        self.fail_marker.unlink(missing_ok=True)

        result = self.invoke(
            "install", {"SWAPZ_FAKE_TAMPER_INSTALLED": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("changed during depmod", result.stderr)
        self.assertIn("artifact=installed_dm-swapz.ko check=sha256 provenance=qualified_report", result.stderr)
        self.assertIn("next=inspect_qualification_and_artifact_bytes_read_only", result.stderr)
        self.assert_absent()

        self.tamper_marker.unlink(missing_ok=True)
        self.depmod_fail_marker.unlink(missing_ok=True)
        result = self.invoke(
            "install", {"SWAPZ_FAKE_DEPMOD_FAIL_ONCE": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("rollback", result.stderr)
        self.assert_absent()

        self.systemctl_fail_marker.unlink(missing_ok=True)
        result = self.invoke(
            "install", {"SWAPZ_FAKE_SYSTEMCTL_FAIL_ONCE": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("rollback", result.stderr)
        self.assert_absent()
        self.assertEqual(self.uninstall_transactions(), [])

    def test_initial_install_rollback_reports_cleanup_exit_status(self):
        failed = self.invoke("install", {
            "SWAPZ_TEST_INSTALL_FAIL_AFTER": "source-created",
            "SWAPZ_FAKE_DEPMOD_FAIL_ONCE": "1",
        })
        self.assertEqual(failed.returncode, 2, failed.stderr)
        self.assertIn("rollback depmod failed (status 45)", failed.stderr)
        self.assertIn("rollback cleanup incomplete", failed.stderr)
        self.assert_absent()
        transactions = list(
            (self.home / "transactions").glob("swapz-package.*"))
        self.assertEqual(len(transactions), 1)
        self.assertEqual(
            json.loads((transactions[0] / "state.json").read_text())["phase"],
            "rollback-incomplete")

        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_absent()
        self.assertFalse(transactions[0].exists())

    def test_upgrade_active_refusal_and_failed_upgrade_restores(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        old_binary = (self.prefix / "sbin/swapzctl").read_bytes()
        old_module = self.installed_module.read_bytes()
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        for flag in ("SWAPZ_TEST_MODULE_ACTIVE", "SWAPZ_TEST_MAPPING_ACTIVE"):
            result = self.invoke("install", {flag: "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.installed_module.read_bytes(), old_module)

        self.fail_marker.unlink(missing_ok=True)
        result = self.invoke(
            "install", {"SWAPZ_FAKE_FAIL_AT": "build"})
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(
            (self.prefix / "sbin/swapzctl").read_bytes(), old_binary)
        self.assertEqual(self.installed_module.read_bytes(), old_module)

        # A stale file matching the accidental historical literal temp name
        # must not prevent PID-scoped atomic CLI restoration.
        # It is still an unowned activation entry: preflight must refuse rather
        # than silently accept or erase it before a transaction is journaled.
        stale_cli_restore = self.prefix / "sbin/.swapzctl.restore.$"
        stale_cli_restore.write_text("foreign stale rollback temp\n")
        self.systemctl_fail_marker.unlink(missing_ok=True)
        result = self.invoke(
            "install", {"SWAPZ_FAKE_SYSTEMCTL_FAIL_ONCE": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("existing package is partial, foreign, or modified",
                      result.stderr)
        self.assertIn("rollback not attempted", result.stderr)
        self.assertEqual(
            (self.prefix / "sbin/swapzctl").read_bytes(), old_binary)
        self.assertEqual(self.installed_module.read_bytes(), old_module)
        self.assertEqual(
            stale_cli_restore.read_text(), "foreign stale rollback temp\n")
        self.assertEqual(
            list((self.home / "transactions").glob("swapz-package.*")), [])
        stale_cli_restore.unlink()
        result = self.invoke(
            "install", {"SWAPZ_FAKE_SYSTEMCTL_FAIL_ONCE": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("daemon-reload", self.systemctl_log.read_text())

        # Deliberate failure after the old CLI is restored must revoke it
        # rather than retain an activatable incomplete upgrade.
        self.systemctl_fail_marker.unlink(missing_ok=True)
        failed_verify = self.invoke("install", {
            "SWAPZ_FAKE_SYSTEMCTL_FAIL_ONCE": "1",
            "SWAPZ_TEST_UPGRADE_ROLLBACK_VERIFY_FAILURE": "1",
        })
        self.assertNotEqual(failed_verify.returncode, 0)
        self.assertIn("previous package restoration failed", failed_verify.stderr)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertFalse(
            (self.prefix / "lib/systemd/system/swapz-primary-mapper.service").exists())
        transactions = list((self.home / "transactions").glob("swapz-package.*"))
        self.assertEqual(len(transactions), 1)
        blocked = self.invoke("install")
        self.assertIn("incomplete package transaction retained", blocked.stderr)

    def test_upgrade_all_mutation_checkpoints_restore_exact_old_package(self):
        initial_install = self.invoke("install")
        self.assertEqual(initial_install.returncode, 0, initial_install.stderr)
        installed_cli = self.prefix / "sbin/swapzctl"
        old_cli = installed_cli.read_bytes()
        old_module = self.installed_module.read_bytes()
        old_package_state = self.installed_package_state()
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()

        # Fail after every backend and activation publication boundary.
        phases = (
            "activation-files-removed", "dkms-removed", "source-removed",
            "source-created", "dkms-added", "dkms-built", "dkms-installed",
            "module-promoted", "depmod-complete", "package-files-published",
            "systemd-reload-complete", "cli-published",
        )
        checkpoint_elapsed_seconds = []
        for phase in phases:
            with self.subTest(phase=phase):
                phase_started = time.monotonic()
                try:
                    result = self.invoke(
                        "install", {"SWAPZ_TEST_INSTALL_FAIL_AFTER": phase})
                except subprocess.TimeoutExpired as error:
                    # Keep TimeoutExpired intact for first-failure attribution.
                    if hasattr(error, "add_note"):
                        previous = ", ".join(
                            f"{name}={seconds:.2f}"
                            for name, seconds in checkpoint_elapsed_seconds)
                        error.add_note(
                            f"checkpoint={phase} elapsed_s="
                            f"{time.monotonic() - phase_started:.2f}; "
                            f"previous_checkpoint_s={previous}")
                    raise
                checkpoint_elapsed_seconds.append(
                    (phase, time.monotonic() - phase_started))
                diagnostics = (
                    "checkpoint_elapsed_s="
                    + ", ".join(
                        f"{name}={seconds:.2f}"
                        for name, seconds in checkpoint_elapsed_seconds)
                    + f"; stdout_tail={result.stdout[-512:]!r}"
                    + f"; stderr_tail={result.stderr[-2048:]!r}")
                self.assertNotEqual(result.returncode, 0, diagnostics)
                self.assertIn("attempting transaction rollback", result.stderr,
                              diagnostics)
                self.assertEqual(installed_cli.read_bytes(), old_cli, diagnostics)
                self.assertEqual(self.installed_module.read_bytes(), old_module,
                                 diagnostics)
                after_package_state = self.installed_package_state()
                changed_package_paths = sorted(
                    path for path in old_package_state.keys() | after_package_state.keys()
                    if old_package_state.get(path) != after_package_state.get(path))
                self.assertFalse(
                    changed_package_paths,
                    f"package payload drift={changed_package_paths[:8]!r} "
                    f"count={len(changed_package_paths)}; {diagnostics}")
                self.assertFalse(
                    list((self.home / "transactions").glob("swapz-package.*")),
                    diagnostics)

    def test_package_state_oracle_detects_noncli_payload_drift(self):
        initial_install = self.invoke("install")
        self.assertEqual(initial_install.returncode, 0, initial_install.stderr)
        original_package_state = self.installed_package_state()
        installed_cli = self.prefix / "sbin/swapzctl"
        original_cli = installed_cli.read_bytes()
        original_module = self.installed_module.read_bytes()
        runtime_health_unit = (
            self.prefix / "lib/systemd/system/swapz-primary-runtime-health.service")
        runtime_health_directory = runtime_health_unit.parent
        original_unit = runtime_health_unit.read_bytes()
        original_mode = stat.S_IMODE(runtime_health_unit.stat().st_mode)
        original_directory_mode = stat.S_IMODE(
            runtime_health_directory.stat().st_mode)

        # The former CLI/module-only oracle cannot detect this unit drift.
        runtime_health_unit.write_bytes(b"regressed-test-runtime-health\n")
        self.assertEqual(installed_cli.read_bytes(), original_cli)
        self.assertEqual(self.installed_module.read_bytes(), original_module)
        self.assertNotEqual(self.installed_package_state(), original_package_state)

        runtime_health_unit.write_bytes(original_unit)
        runtime_health_unit.chmod(0o600)
        self.assertNotEqual(self.installed_package_state(), original_package_state)
        runtime_health_unit.chmod(original_mode)

        # Directory metadata and unexpected DKMS sibling images are package
        # state too; the previous full-state oracle silently omitted both.
        runtime_health_directory.chmod(
            original_directory_mode ^ stat.S_IXOTH)
        self.assertNotEqual(self.installed_package_state(), original_package_state)
        runtime_health_directory.chmod(original_directory_mode)

        unexpected_module = self.installed_module.with_name(
            self.installed_module.name + ".zst")
        unexpected_module.write_bytes(b"unexpected-module-variant\n")
        unexpected_module.chmod(0o644)
        self.assertNotEqual(self.installed_package_state(), original_package_state)
        unexpected_module.unlink()
        self.assertEqual(self.installed_package_state(), original_package_state)

    def test_dkms_installed_status_requires_exact_version_kernel_and_one_record(self):
        installed = self.invoke("install")
        self.assertEqual(installed.returncode, 0, installed.stderr)
        correct_status = (
            f"swapz/{VERSION}, {self.kernel_release}, x86_64: installed")
        invalid_statuses = (
            f"swapz/{VERSION}, {self.kernel_release}-other, x86_64: installed",
            f"swapz/3.0.0-alpha.99999, {self.kernel_release}, x86_64: installed",
            f"other/{VERSION}, {self.kernel_release}, x86_64: installed",
            correct_status + "\n" + correct_status,
            f"swapz/{VERSION}, {self.kernel_release}, x86_64: built",
            f"swapz/{VERSION}, {self.kernel_release}, x86_64: installed (stale)",
            f"swapz/{VERSION}, {self.kernel_release}, x86_64: built"
            " (Differences between built and installed modules)",
            correct_status + " (Differences between built and installed modules)" * 2,
            correct_status + " (Original modules exist)",
        )
        for status in invalid_statuses:
            with self.subTest(status=status):
                overrides = {"SWAPZ_FAKE_DKMS_STATUS_OVERRIDE": status}
                for action in ("install", "uninstall"):
                    result = self.invoke(action, overrides)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn("current-kernel DKMS state", result.stderr)
                    self.assertIn(
                        "artifact=current_kernel_dkms_registration "
                        "check=exact_installed_state expected=one_exact_installed_record "
                        "observed=missing_stale_or_ambiguous",
                        result.stderr,
                    )
                    self.assert_installed_exact()
        # Older DKMS comma-separated output is accepted only when exact.
        accepted = self.invoke("install", {
            "SWAPZ_FAKE_DKMS_STATUS_OVERRIDE":
                f"swapz, {VERSION}, {self.kernel_release}, x86_64: installed"})
        self.assertEqual(accepted.returncode, 0, accepted.stderr)

    def test_all_compressed_dkms_candidates_and_mixed_image_refusal(self):
        for suffix in (".zst", ".xz", ".gz"):
            with self.subTest(suffix=suffix):
                installed = self.invoke(
                    "install", {"SWAPZ_FAKE_DKMS_MODULE_SUFFIX": suffix})
                self.assertEqual(installed.returncode, 0, installed.stderr)
                self.assert_installed_exact()
                self.assertFalse(Path(str(self.installed_module) + suffix).exists())
                removed = self.invoke(
                    "uninstall", {"SWAPZ_FAKE_DKMS_MODULE_SUFFIX": suffix})
                self.assertEqual(removed.returncode, 0, removed.stderr)
                self.assert_absent()

        mixed = self.invoke("install", {
            "SWAPZ_FAKE_DKMS_EXTRA_MODULE_SUFFIX": ".xz"})
        self.assertNotEqual(mixed.returncode, 0)
        self.assertIn("unexpected DKMS module paths", mixed.stderr)
        self.assertIn(
            "artifact=current_kernel_module_image_set "
            "check=dkms_install_output expected=exactly_one_module_image "
            "observed=missing_or_ambiguous",
            mixed.stderr,
        )
        self.assert_absent()
        self.assertFalse(list((self.home / "transactions").glob("swapz-package.*")))

    def test_compressed_xz_uninstall_completes_after_slow_durable_fsync(self):
        codec_variant = ".xz"
        installed = self.invoke(
            "install", {"SWAPZ_FAKE_DKMS_MODULE_SUFFIX": codec_variant})
        self.assertEqual(installed.returncode, 0, installed.stderr)
        self.assert_installed_exact()

        # Interpose only in this sandbox's inline Python durability calls.
        # Sleep at exactly one fsync boundary, then perform the real fsync.
        marker = self.home / "slow-fsync.once"
        self.tool("python3", (
            f"#!{sys.executable}\n"
            "import os\n"
            "import sys\n"
            "import time\n"
            "original_fsync = os.fsync\n"
            "def slow_fsync(descriptor):\n"
            "    try:\n"
            "        marker_descriptor = os.open(\n"
            "            os.environ['SWAPZ_TEST_SLOW_FSYNC_MARKER'],\n"
            "            os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)\n"
            "    except FileExistsError:\n"
            "        pass\n"
            "    else:\n"
            "        os.close(marker_descriptor)\n"
            "        time.sleep(float(os.environ['SWAPZ_TEST_SLOW_FSYNC_SECONDS']))\n"
            "    return original_fsync(descriptor)\n"
            "os.fsync = slow_fsync\n"
            "if len(sys.argv) < 2 or sys.argv[1] != '-':\n"
            "    raise SystemExit(92)\n"
            "sys.argv = sys.argv[1:]\n"
            "exec(compile(sys.stdin.read(), '<stdin>', 'exec'))\n"
        ))
        start_time = time.monotonic()
        removed = self.invoke("uninstall", {
            "SWAPZ_FAKE_DKMS_MODULE_SUFFIX": codec_variant,
            "SWAPZ_TEST_SLOW_FSYNC_MARKER": str(marker),
            "SWAPZ_TEST_SLOW_FSYNC_SECONDS": "16",
        })
        elapsed = time.monotonic() - start_time
        self.assertTrue(marker.exists(), "durability shim was not reached")
        self.assertGreater(elapsed, 15, "slow fsync did not exceed old watchdog")
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assert_absent()
        self.assertFalse(self.dkms_state.exists())
        self.assertEqual(self.uninstall_transactions(), [])

    def test_mixed_compressed_rollback_fails_closed(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        failed = self.invoke("install", {
            "SWAPZ_FAKE_DKMS_EXTRA_MODULE_SUFFIX": ".gz"})
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("previous package restoration failed", failed.stderr)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertEqual(len(list(
            (self.home / "transactions").glob("swapz-package.*"))), 1)
        refused = self.invoke("install")
        self.assertIn("incomplete package transaction retained", refused.stderr)

    def test_compressed_dkms_image_is_normalized_during_rollbacks(self):
        compressed_module = Path(str(self.installed_module) + ".zst")
        compressed_env = {"SWAPZ_FAKE_DKMS_MODULE_SUFFIX": ".zst"}

        first = self.invoke("install", compressed_env)
        self.assertEqual(first.returncode, 0, first.stderr)
        old_cli = (self.prefix / "sbin/swapzctl").read_bytes()
        old_module = self.installed_module.read_bytes()
        self.assertFalse(compressed_module.exists())

        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        failed_upgrade = self.invoke("install", {
            **compressed_env,
            "SWAPZ_FAKE_SYSTEMCTL_FAIL_ONCE": "1",
        })
        self.assertNotEqual(failed_upgrade.returncode, 0)
        self.assertIn("attempting transaction rollback", failed_upgrade.stderr)
        self.assertEqual(
            (self.prefix / "sbin/swapzctl").read_bytes(), old_cli)
        self.assertEqual(self.installed_module.read_bytes(), old_module)
        self.assertFalse(compressed_module.exists())
        self.assertFalse(
            list((self.home / "transactions").glob("swapz-package.*")))

        failed_uninstall = self.invoke("uninstall", {
            **compressed_env,
            "SWAPZ_TEST_UNINSTALL_FAIL_AFTER": "dkms-removed",
        })
        self.assertNotEqual(failed_uninstall.returncode, 0)
        self.assertIn("attempting transaction rollback", failed_uninstall.stderr)
        self.assertEqual(
            (self.prefix / "sbin/swapzctl").read_bytes(), old_cli)
        self.assertEqual(self.installed_module.read_bytes(), old_module)
        self.assertFalse(compressed_module.exists())
        self.assertEqual(self.uninstall_transactions(), [])

    def test_noncli_payload_changed_during_reload_never_publishes_cli(self):
        first = self.invoke("install", {"SWAPZ_FAKE_TAMPER_BEFORE_CLI": "1"})
        self.assertNotEqual(first.returncode, 0)
        self.assertIn("before CLI publication", first.stderr)
        self.assert_absent()
        self.assertFalse(list(
            (self.home / "transactions").glob("swapz-package.*")))

    def test_upgrade_rechecks_userspace_before_restoring_activation(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        old_cli = (self.prefix / "sbin/swapzctl").read_bytes()
        old_module = self.installed_module.read_bytes()
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        failed = self.invoke("install", {"SWAPZ_FAKE_TAMPER_BEFORE_CLI": "1"})
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("before CLI publication", failed.stderr)
        self.assertEqual((self.prefix / "sbin/swapzctl").read_bytes(), old_cli)
        self.assertEqual(self.installed_module.read_bytes(), old_module)
        self.assertFalse(list(
            (self.home / "transactions").glob("swapz-package.*")))

    def test_install_cli_only_published_after_systemd_reload(self):
        gated = {"SWAPZ_TEST_ASSERT_CLI_ABSENT_AT_RELOAD": "1"}
        first = self.invoke("install", gated)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assert_installed_exact()
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        upgraded = self.invoke("install", gated)
        self.assertEqual(upgraded.returncode, 0, upgraded.stderr)
        self.assert_installed_exact()

    def interrupt_upgrade_with_snapshot(
            self, corrupt_backup, corrupt_metadata=False,
            corrupt_journal_metadata=False, collide_journal_temp=False,
            missing_journal=False, substitute_directory=False,
            unsafe_transaction_mode=False, corrupt_journal_phase=False,
            oversized_journal=False):
        self.assertEqual(self.invoke("install").returncode, 0)
        old_module = self.installed_module.read_bytes()
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        environment = dict(self.env, SWAPZ_FAKE_REMOVE_SLEEP="30")
        process = subprocess.Popen(
            ["bash", str(self.script), "install", str(self.prefix)],
            cwd=self.repo_root, env=environment, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if self.remove_sleep_marker.exists():
                    break
                time.sleep(0.05)
            else:
                self.fail("upgrade DKMS removal did not start")

            transactions = list(
                (self.home / "transactions").glob("swapz-package.*"))
            self.assertEqual(len(transactions), 1)
            transaction = transactions[0]
            state_path = transaction / "state.json"
            self.assertEqual(state_path.stat().st_mode & 0o777, 0o600)
            state = json.loads(state_path.read_text())
            self.assertEqual(state["schema"], "swapz-package-install-v1")
            self.assertEqual(state["phase"], "removing-dkms")
            self.assertTrue(state["backup_files"])
            for entry in state["backup_files"]:
                self.assertEqual(
                    sha256(transaction / "backup" / entry["path"]),
                    entry["sha256"])
            # The old CLI is revoked before DKMS begins replacing its module.
            self.assertFalse((self.prefix / "sbin/swapzctl").exists())
            if corrupt_backup:
                (transaction / "backup/source/dkms.conf").write_bytes(
                    b"corrupted-rollback-snapshot\n")
            if corrupt_metadata:
                # Byte-exact content is insufficient if snapshot permissions
                # have changed since the prepared journal checkpoint.
                (transaction / "backup/source/dkms.conf").chmod(0o666)
            if corrupt_journal_metadata:
                state_path.chmod(0o666)
            journal_temp_sentinel = None
            if collide_journal_temp:
                journal_temp_sentinel = self.home / "journal-temp-sentinel"
                journal_temp_sentinel.write_bytes(b"must-not-change\n")
                (transaction / "state.json.tmp").symlink_to(
                    journal_temp_sentinel)

            if missing_journal:
                state_path.unlink()
            if unsafe_transaction_mode:
                transaction.chmod(0o755)
            if corrupt_journal_phase:
                state["phase"] = "unrecognized-package-phase"
                state_path.write_text(
                    json.dumps(state, sort_keys=True, separators=(",", ":")) + "\n")
            if oversized_journal:
                state_path.write_bytes(b" " * (1024 * 1024 + 1))
            if substitute_directory:
                original = transaction.with_name(
                    transaction.name + ".original")
                transaction.rename(original)
                # A private, same-owner directory behind the symlink must not
                # make rollback accept a substituted transaction anchor.
                transaction.symlink_to(original, target_is_directory=True)

            os.killpg(process.pid, signal.SIGTERM)
            stdout, stderr = process.communicate(timeout=HANG_GUARD_SECONDS)
            self.assertEqual(process.returncode, 143, stdout + "\n" + stderr)
            if collide_journal_temp:
                self.assertIn("install rollback snapshot invalid", stderr)
                self.assertEqual(
                    journal_temp_sentinel.read_bytes(), b"must-not-change\n")
                self.assertFalse((self.prefix / "sbin/swapzctl").exists())
                self.assertEqual(
                    len(list((self.home / "transactions").glob(
                        "swapz-package.*"))), 1)
                refused = self.invoke("install")
                self.assertIn("incomplete package transaction retained",
                              refused.stderr)
            elif (corrupt_backup or corrupt_metadata or corrupt_journal_metadata
                  or missing_journal or substitute_directory
                  or unsafe_transaction_mode or corrupt_journal_phase
                  or oversized_journal):
                self.assertIn("rollback snapshot invalid", stderr)
                self.assertFalse((self.prefix / "sbin/swapzctl").exists())
                # The relocated original and substituted link are both stale.
                expected_transactions = 2 if substitute_directory else 1
                self.assertEqual(
                    len(list((self.home / "transactions").glob(
                        "swapz-package.*"))), expected_transactions)
                refused = self.invoke("install")
                self.assertIn("incomplete package transaction retained",
                              refused.stderr)
            else:
                self.assertEqual(
                    self.installed_module.read_bytes(), old_module)
                self.assertTrue((self.prefix / "sbin/swapzctl").exists())
                self.assertFalse(
                    list((self.home / "transactions").glob("swapz-package.*")))
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate(timeout=HANG_GUARD_SECONDS)

    def test_interrupted_upgrade_restores_journaled_snapshot(self):
        self.interrupt_upgrade_with_snapshot(corrupt_backup=False)

    def test_corrupt_upgrade_snapshot_quarantines_activation(self):
        self.interrupt_upgrade_with_snapshot(corrupt_backup=True)

    def test_upgrade_snapshot_metadata_tamper_quarantines_activation(self):
        self.interrupt_upgrade_with_snapshot(
            corrupt_backup=False, corrupt_metadata=True)

    def test_upgrade_journal_metadata_tamper_quarantines_activation(self):
        self.interrupt_upgrade_with_snapshot(
            corrupt_backup=False, corrupt_journal_metadata=True)

    def test_missing_rollback_journal_quarantines_activation(self):
        self.interrupt_upgrade_with_snapshot(
            corrupt_backup=False, missing_journal=True)

    def test_directory_substitution_quarantines_activation(self):
        self.interrupt_upgrade_with_snapshot(
            corrupt_backup=False, substitute_directory=True)

    def test_unsafe_transaction_directory_mode_quarantines_activation(self):
        self.interrupt_upgrade_with_snapshot(
            corrupt_backup=False, unsafe_transaction_mode=True)

    def test_oversized_rollback_journal_quarantines_activation(self):
        self.interrupt_upgrade_with_snapshot(
            corrupt_backup=False, oversized_journal=True)

    def test_noncanonical_rollback_phase_quarantines_activation(self):
        self.interrupt_upgrade_with_snapshot(
            corrupt_backup=False, corrupt_journal_phase=True)

    def test_unsafe_transaction_parent_permissions_refuse_before_mutation(self):
        transaction_parent = self.home / "transactions"
        transaction_parent.mkdir(mode=0o700)
        transaction_parent.chmod(0o755)
        first = self.invoke("install")
        self.assertNotEqual(first.returncode, 0)
        self.assertIn("unsafe package transaction directory", first.stderr)
        self.assert_absent()

        transaction_parent.chmod(0o700)
        self.assertEqual(self.invoke("install").returncode, 0)
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        transaction_parent.chmod(0o777)
        upgrade = self.invoke("install")
        self.assertNotEqual(upgrade.returncode, 0)
        self.assertIn("unsafe package transaction directory", upgrade.stderr)
        self.assertTrue((self.prefix / "sbin/swapzctl").exists())
        self.assertFalse(list(transaction_parent.glob("swapz-package.*")))

    def test_preparation_journal_write_failure_does_not_touch_live_state(self):
        first = self.invoke("install", {
            "SWAPZ_TEST_FAIL_TRANSACTION_PHASE": "prepared"})
        self.assertNotEqual(first.returncode, 0)
        self.assert_absent()
        self.assertFalse(list(
            (self.home / "transactions").glob("swapz-package.*")))

    def test_stale_unjournaled_transaction_blocks_new_install(self):
        parent = self.home / "transactions"
        parent.mkdir(mode=0o700)
        stale = parent / "swapz-package.stale-without-state"
        stale.mkdir(mode=0o700)
        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("incomplete package transaction retained", result.stderr)
        self.assert_absent()

    def test_transaction_journal_mode_is_durable_before_publish(self):
        source = self.script.read_text()
        start = source.index("temporary_flags = (os.O_WRONLY | os.O_CREAT")
        end = source.index("os.replace(temporary, final)", start)
        journal_write = source[start:end]
        self.assertIn("os.O_EXCL", journal_write)
        self.assertIn("os.O_NOFOLLOW", journal_write)
        mode_set = journal_write.index("os.fchmod(stream.fileno(), 0o600)")
        durable_write = journal_write.index("os.fsync(stream.fileno())")
        self.assertLess(mode_set, durable_write)
        self.assertNotIn('temporary.open("w"', journal_write)

    def test_stale_journal_temp_symlink_is_never_followed(self):
        self.interrupt_upgrade_with_snapshot(
            corrupt_backup=False, collide_journal_temp=True)

    def test_upgrade_rollback_dkms_status_uncertainty_revokes_activation(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        failed = self.invoke("install", {
            "SWAPZ_FAKE_SYSTEMCTL_FAIL_ONCE": "1",
            "SWAPZ_FAKE_STATUS_FAIL_AFTER_BUILDS": "3",
        })
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("previous package restoration failed", failed.stderr)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        transactions = list(
            (self.home / "transactions").glob("swapz-package.*"))
        self.assertEqual(len(transactions), 1)
        state = json.loads((transactions[0] / "state.json").read_text())
        self.assertEqual(state["phase"], "rollback-incomplete")

    def test_uninstall_rollback_dkms_status_uncertainty_revokes_activation(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        failed = self.invoke("uninstall", {
            "SWAPZ_TEST_UNINSTALL_FAIL_AFTER": "dkms-removed",
            "SWAPZ_FAKE_STATUS_FAIL_AFTER_BUILDS": "2",
        })
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("rollback incomplete", failed.stderr)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        transactions = self.uninstall_transactions()
        self.assertEqual(len(transactions), 1)
        state = json.loads((transactions[0] / "state.json").read_text())
        self.assertEqual(state["phase"], "rollback-incomplete")

    def test_upgrade_rollback_resolves_module_before_restoring_cli(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        self.systemctl_fail_marker.unlink(missing_ok=True)

        failed = self.invoke("install", {
            "SWAPZ_FAKE_SYSTEMCTL_FAIL_ONCE": "1",
            "SWAPZ_FAKE_MODULE_LOOKUP_FAIL_AFTER_BUILDS": "3",
        })
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("previous package restoration failed", failed.stderr)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertFalse(self.module_lookup_saw_cli_marker.exists())
        transactions = list(
            (self.home / "transactions").glob("swapz-package.*"))
        self.assertEqual(len(transactions), 1)

    def test_uninstall_rollback_resolves_module_before_restoring_cli(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        failed = self.invoke("uninstall", {
            "SWAPZ_TEST_UNINSTALL_FAIL_AFTER": "dkms-removed",
            "SWAPZ_FAKE_MODULE_LOOKUP_FAIL_AFTER_BUILDS": "2",
        })
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("rollback incomplete", failed.stderr)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertFalse(self.module_lookup_saw_cli_marker.exists())
        transactions = self.uninstall_transactions()
        self.assertEqual(len(transactions), 1)

    def test_upgrade_refuses_primary_runtime_authority(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        old_binary = (self.prefix / "sbin/swapzctl").read_bytes()
        old_module = self.installed_module.read_bytes()

        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        runtime_state = self.home / "run/swapz"
        runtime_state.mkdir(parents=True)

        state = runtime_state / "primary-state.json"
        state.write_text('{"schema":"synthetic-runtime-state"}\n')
        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("primary runtime state exists", result.stderr)
        self.assertEqual((self.prefix / "sbin/swapzctl").read_bytes(), old_binary)
        self.assertEqual(self.installed_module.read_bytes(), old_module)
        state.unlink()

        marker = runtime_state / "partition-f13428f6-01.active"
        marker.write_text("synthetic ownership marker\n")
        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("primary partition ownership marker exists", result.stderr)
        self.assertEqual((self.prefix / "sbin/swapzctl").read_bytes(), old_binary)
        self.assertEqual(self.installed_module.read_bytes(), old_module)
        marker.unlink()

        # An exact repeat install is a byte-for-byte no-op and may return before
        # the mutation guard because it cannot invalidate recovery ownership.
        self.module.write_bytes(old_module)
        self.write_report()
        state.write_text('{"schema":"synthetic-recovery"}\n')
        repeated = self.invoke("install")
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertIn("already matches", repeated.stdout)

    def test_foreign_monitor_payload_refuses_admission(self):
        health = self.prefix / "sbin/swapz-primary-runtime-health"
        health.parent.mkdir(parents=True, exist_ok=True)
        health.write_bytes(b"foreign-runtime-health\n")
        health.chmod(0o755)
        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("partial, foreign, or modified", result.stderr)
        self.assertEqual(health.read_bytes(), b"foreign-runtime-health\n")
        self.assertFalse(self.installed_module.exists())

    def test_foreign_module_resolution_refuses_uninstall(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        foreign = self.home / "foreign-module-resolution.ko"
        foreign.write_bytes(b"foreign module\n")
        failed = self.invoke(
            "uninstall", {"SWAPZ_FAKE_MODULE_LOOKUP": str(foreign)})
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("foreign, absent or modified", failed.stderr)
        self.assertIn(
            "artifact=installed_dm-swapz.ko check=module_lookup "
            "expected=qualified_owned_current_kernel_image "
            "observed=foreign_path command_status=0",
            failed.stderr,
        )
        self.assertIn("next=inspect_modinfo_module_path_read_only",
                      failed.stderr)
        self.assertNotIn(str(self.home), failed.stderr)
        self.assert_installed_exact()
        self.assertEqual(self.uninstall_transactions(), [])

    def test_qualified_digest_cannot_be_rebased_by_binary_manifest(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        source = self.home / "usr/src" / ("swapz-" + VERSION)
        binary = self.prefix / "sbin/swapzctl"
        binary.write_bytes(b"tampered-userspace-with-rebased-manifest\n")
        binary.chmod(0o755)

        manifest = source / ".swapz-binaries.sha256"
        rewritten = []
        replaced = False
        for line in manifest.read_text().splitlines():
            digest, path = line.split(None, 1)
            if path == str(binary):
                digest = sha256(binary)
                replaced = True
            rewritten.append(f"{digest}  {path}\n")
        self.assertTrue(replaced)
        manifest.write_text("".join(rewritten))
        manifest.chmod(0o644)

        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("partial, foreign, or modified", result.stderr)
        self.assertEqual(
            binary.read_bytes(),
            b"tampered-userspace-with-rebased-manifest\n")

    def test_metadata_tamper_cannot_enter_legacy_upgrade_path(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        source = self.home / "usr/src" / ("swapz-" + VERSION)
        for path, original_mode in (
            (self.prefix / "sbin/swapzctl", 0o755),
            (self.prefix / "sbin/swapz-primary-runtime-health", 0o755),
            (self.prefix / "lib/systemd/system/swapz-primary-runtime-health.service", 0o644),
            (self.installed_module, 0o644),
            (source / ".swapz-qualification", 0o644),
        ):
            with self.subTest(path=path.name):
                path.chmod(0o666)
                try:
                    log_before = self.dkms_log.read_text()
                    result = self.invoke("install")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("partial, foreign, or modified", result.stderr)
                    self.assertEqual(self.dkms_log.read_text(), log_before)
                    self.assertEqual(path.stat().st_mode & 0o777, 0o666)
                finally:
                    path.chmod(original_mode)

    def test_legacy_upgrade_failure_restores_verified_legacy_install(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        original_cli = (self.prefix / "sbin/swapzctl").read_bytes()
        original_module = self.installed_module.read_bytes()
        source = self.home / "usr/src" / ("swapz-" + VERSION)
        (source / ".swapz-qualification").unlink()
        # Represent a verified installation from before Agent 9 added the
        # observer: neither monitoring artifact nor manifest line exists.
        self.remove_from_installed_package(
            self.prefix / "sbin/swapz-primary-runtime-health",
            self.prefix / "lib/systemd/system/swapz-primary-runtime-health.service",
            *self.kernel_support_paths())
        manifest = source / ".swapz-sources.sha256"
        manifest.write_text("".join(
            line for line in manifest.read_text().splitlines(keepends=True)
            if ".swapz-qualification" not in line))

        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        result = self.invoke("install", {"SWAPZ_FAKE_FAIL_AT": "build"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("attempting transaction rollback", result.stderr)
        self.assertEqual(
            (self.prefix / "sbin/swapzctl").read_bytes(), original_cli)
        self.assertEqual(self.installed_module.read_bytes(), original_module)
        self.assertFalse((source / ".swapz-qualification").exists())
        self.assertFalse((self.prefix / "sbin/swapz-primary-runtime-health").exists())
        self.assertFalse((self.prefix / "lib/systemd/system/swapz-primary-runtime-health.service").exists())
        self.assertFalse(list((self.home / "transactions").glob("swapz-package.*")))

    def test_recover_interrupted_legacy_upgrade_restores_legacy_snapshot(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        original_cli = (self.prefix / "sbin/swapzctl").read_bytes()
        original_module = self.installed_module.read_bytes()
        source = self.home / "usr/src" / ("swapz-" + VERSION)
        (source / ".swapz-qualification").unlink()
        self.remove_from_installed_package(
            self.prefix / "sbin/swapz-primary-runtime-health",
            self.prefix / "lib/systemd/system/swapz-primary-runtime-health.service",
            *self.kernel_support_paths())
        source_manifest = source / ".swapz-sources.sha256"
        source_manifest.write_text("".join(
            line for line in source_manifest.read_text().splitlines(keepends=True)
            if ".swapz-qualification" not in line))

        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        transaction = self.kill_at_durable_phase(
            "install", "package-files-published")
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertEqual(
            (self.prefix / "sbin/swapzctl").read_bytes(), original_cli)
        self.assertEqual(self.installed_module.read_bytes(), original_module)
        self.assertFalse((source / ".swapz-qualification").exists())
        self.assertFalse(
            (self.prefix / "sbin/swapz-primary-runtime-health").exists())
        self.assertFalse(
            (self.prefix / "lib/systemd/system/"
             "swapz-primary-runtime-health.service").exists())
        self.assertFalse(transaction.exists())
        self.assertEqual(self.invoke("recover").returncode, 0)

    def test_package_from_before_kernel_support_upgrades_and_uninstalls(self):
        for action in ("upgrade", "failed upgrade", "interrupted upgrade", "uninstall"):
            with self.subTest(action=action):
                self.module.write_bytes(b"first-qualified-module\n")
                self.write_report()
                self.assertEqual(self.invoke("install").returncode, 0)
                self.remove_from_installed_package(*self.kernel_support_paths())
                before = self.installed_package_state()
                self.module.write_bytes(b"replacement-qualified-module\n")
                self.write_report()
                if action == "upgrade":
                    result = self.invoke("install")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assert_installed_exact()
                elif action == "failed upgrade":
                    result = self.invoke("install", {"SWAPZ_FAKE_FAIL_AT": "build"})
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("previous installation verified", result.stderr)
                    self.assertEqual(self.installed_package_state().keys(), before.keys())
                elif action == "interrupted upgrade":
                    self.kill_at_durable_phase("install", "package-files-published")
                    recovered = self.invoke("recover")
                    self.assertEqual(recovered.returncode, 0, recovered.stderr)
                    self.assertEqual(self.installed_package_state().keys(), before.keys())
                removed = self.invoke("uninstall")
                self.assertEqual(removed.returncode, 0, removed.stderr)
                self.assert_absent()

    def test_partial_or_altered_kernel_support_is_not_an_old_package(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        for path in self.kernel_support_paths():
            content, mode = path.read_bytes(), path.stat().st_mode & 0o777
            for change in ("removed", "altered", "writable"):
                with self.subTest(path=path.name, change=change):
                    if change == "removed":
                        path.unlink()
                    elif change == "altered":
                        path.write_bytes(content + b"# changed\n")
                    else:
                        path.chmod(0o666)
                    for action in ("install", "uninstall"):
                        refused = self.invoke(action)
                        self.assertNotEqual(refused.returncode, 0)
                        self.assertIn("modified", refused.stderr)
                    path.write_bytes(content)
                    path.chmod(mode)
        self.assertEqual(self.invoke("uninstall").returncode, 0)

    def test_refusal_names_the_file_with_a_second_hard_link(self):
        # A profiler's build-ID cache links installed files. No digest changes.
        self.assertEqual(self.invoke("install").returncode, 0)
        for path in (self.prefix / "sbin/swapzctl", self.installed_module):
            extra = self.home / "second-link"
            os.link(path, extra)
            for action in ("install", "uninstall"):
                with self.subTest(path=path.name, action=action):
                    self.module.write_bytes(self.module.read_bytes() + b"x")
                    self.write_report()
                    refused = self.invoke(action)
                    self.assertNotEqual(refused.returncode, 0)
                    named = [line for line in refused.stderr.splitlines()
                             if "check=file_metadata" in line]
                    self.assertEqual(len(named), 1, refused.stderr)
                    self.assertIn(f"artifact={path.name} ", named[0])
                    self.assertIn("_links_2 ", named[0])
                    self.assertNotIn(str(self.home), refused.stderr)
            extra.unlink()
        self.assertEqual(self.invoke("uninstall").returncode, 0)

    def test_refusal_names_every_file_with_a_wrong_mode(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        changed = [self.prefix / "sbin/swapz-primary-boot-verify",
                   *self.kernel_support_paths()]
        modes = {path: path.stat().st_mode & 0o777 for path in changed}
        for path in changed:
            path.chmod(0o666)
        refused = self.invoke("uninstall")
        self.assertNotEqual(refused.returncode, 0)
        named = sorted(line.split("artifact=")[1].split()[0]
                       for line in refused.stderr.splitlines()
                       if "check=file_metadata" in line and "_mode_666_links_1 " in line)
        self.assertEqual(named, sorted(path.name for path in changed))
        self.assertNotIn(str(self.home), refused.stderr)
        for path, mode in modes.items():
            path.chmod(mode)
        removed = self.invoke("uninstall")
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertNotIn("check=file_metadata", removed.stderr)

    def test_uninstall_failed_reverification_revokes_activation(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        failed = self.invoke("uninstall", {
            "SWAPZ_TEST_UNINSTALL_FAIL_AFTER": "dkms-removed",
            "SWAPZ_TEST_UNINSTALL_ROLLBACK_VERIFY_FAILURE": "1",
        })
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("rollback incomplete", failed.stderr)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertFalse(
            (self.prefix / "lib/systemd/system/swapz-primary-mapper.service").exists())
        transactions = self.uninstall_transactions()
        self.assertEqual(len(transactions), 1)
        state = json.loads((transactions[0] / "state.json").read_text())
        self.assertEqual(state["phase"], "rollback-incomplete")
        for entry in state["backup_files"]:
            self.assertEqual(
                sha256(transactions[0] / "backup" / entry["path"]),
                entry["sha256"])
        blocked = self.invoke("install")
        self.assertIn("incomplete package transaction retained", blocked.stderr)
        self.assertFalse((self.prefix / "sbin/swapz-primary-runtime-health").exists())

    def test_upgrade_terminal_rollback_journal_failure_quarantines(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        failed = self.invoke("install", {
            "SWAPZ_TEST_INSTALL_FAIL_AFTER": "dkms-removed",
            "SWAPZ_TEST_FAIL_TRANSACTION_PHASE": "rolled-back",
        })
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("previous package restoration failed", failed.stderr)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        transactions = list((self.home / "transactions").glob("swapz-package.*"))
        self.assertEqual(len(transactions), 1)
        state = json.loads((transactions[0] / "state.json").read_text())
        self.assertEqual(state["phase"], "rollback-incomplete")
        for entry in state["backup_files"]:
            self.assertEqual(
                sha256(transactions[0] / "backup" / entry["path"]),
                entry["sha256"])
        refused = self.invoke("uninstall")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("incomplete package transaction retained", refused.stderr)

    def test_uninstall_terminal_rollback_journal_failure_quarantines(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        failed = self.invoke("uninstall", {
            "SWAPZ_TEST_UNINSTALL_FAIL_AFTER": "dkms-removed",
            "SWAPZ_TEST_FAIL_TRANSACTION_PHASE": "rolled-back",
        })
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("rollback incomplete", failed.stderr)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        transactions = self.uninstall_transactions()
        self.assertEqual(len(transactions), 1)
        state = json.loads((transactions[0] / "state.json").read_text())
        self.assertEqual(state["phase"], "rollback-incomplete")

    def test_uninstall_unit_queries_distinguish_static_and_fail_closed(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        # systemctl is-enabled returns success for a static passive .swap
        # unit even though it cannot be enabled through an [Install] link.
        for overrides, expected in (
            ({"SWAPZ_FAKE_ACTIVE_SYSTEMD_UNIT":
              "swapz-primary-runtime-health.service"}, "is active"),
            ({"SWAPZ_FAKE_ACTIVE_SYSTEMD_UNIT":
              "swapz-primary-kernel.service"}, "is active"),
            ({"SWAPZ_FAKE_ENABLED_SYSTEMD_UNIT":
              "swapz-primary-runtime-health.service"}, "is enabled"),
            ({"SWAPZ_FAKE_SYSTEMCTL_QUERY_FAILURE": "1"}, "cannot verify"),
        ):
            with self.subTest(overrides=overrides):
                result = self.invoke("uninstall", overrides)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stderr)
                self.assert_installed_exact()
                self.assertEqual(self.uninstall_transactions(), [])

        removed = self.invoke("uninstall")
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assert_absent()

    def test_uninstall_refuses_active_mapping_or_module(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        for flag in ("SWAPZ_TEST_MAPPING_ACTIVE", "SWAPZ_TEST_MODULE_ACTIVE"):
            result = self.invoke("uninstall", {flag: "1"})
            self.assertNotEqual(result.returncode, 0)
            if flag == "SWAPZ_TEST_MODULE_ACTIVE":
                self.assertIn(
                    "BLOCKED: loaded module; refusing DKMS removal",
                    result.stderr)
                self.assertIn("phase=uninstall preflight", result.stderr)
                self.assertIn("rollback not attempted", result.stderr)
            self.assertTrue((self.prefix / "sbin/swapzctl").exists())
            self.assertTrue(self.installed_module.exists())

    def test_uninstall_every_destructive_transition_rolls_back(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        phases = (
            "activation-files-removed",
            "dkms-removed",
            "source-removed",
            "installed-module-removed",
            "depmod-complete",
            "systemd-reload-complete",
        )
        for phase in phases:
            with self.subTest(phase=phase):
                result = self.invoke(
                    "uninstall", {"SWAPZ_TEST_UNINSTALL_FAIL_AFTER": phase})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("attempting transaction rollback", result.stderr)
                self.assert_installed_exact()
                self.assertEqual(self.uninstall_transactions(), [])

        self.fail_marker.unlink(missing_ok=True)
        result = self.invoke(
            "uninstall", {"SWAPZ_FAKE_FAIL_AT": "remove"})
        self.assertNotEqual(result.returncode, 0)
        self.assert_installed_exact()
        self.assertEqual(self.uninstall_transactions(), [])

    def test_uninstall_after_dkms_removal_uses_uninstall_snapshot_identity(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        stopped = self.invoke("uninstall", {
            "SWAPZ_TEST_UNINSTALL_FAIL_AFTER": "dkms-removed",
        })
        self.assertEqual(stopped.returncode, 2, stopped.stderr)
        self.assertIn("uninstall rollback succeeded", stopped.stderr)
        self.assertNotIn("unbound variable", stopped.stderr)
        self.assert_installed_exact()
        self.assertEqual(self.uninstall_transactions(), [])
        self.assertEqual(self.invoke("recover").returncode, 0)

    def test_uninstall_cleanup_failure_is_not_masked_by_rollback_context(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        helper_dir = self.prefix / "libexec/swapz"
        helper_dir.chmod(0o555)
        try:
            failed = self.invoke("uninstall")
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("attempting transaction rollback", failed.stderr)
            self.assertIn("activation quarantine failed", failed.stderr)
            self.assertIn("rollback incomplete", failed.stderr)
            self.assertNotIn(str(self.home), failed.stderr)
            # The CLI is removed before the unwritable helper directory makes
            # rm fail, so retained package rollback state remains deactivated.
            self.assertFalse((self.prefix / "sbin/swapzctl").exists())
            transactions = self.uninstall_transactions()
            self.assertEqual(len(transactions), 1)
            state = json.loads((transactions[0] / "state.json").read_text())
            self.assertEqual(state["phase"], "rollback-incomplete")
        finally:
            helper_dir.chmod(0o755)

        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_installed_exact()
        self.assertEqual(self.uninstall_transactions(), [])

    def test_uninstall_quarantine_durability_failure_is_reported(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        failed = self.invoke("uninstall", {
            # Reuse the recovery fsync fault seam to fail every package
            # durability boundary in this hermetic invocation.
            "SWAPZ_PACKAGE_RECOVERY_ACTIVE": "1",
            "SWAPZ_TEST_RECOVERY_IO_FAILURE": "fsync",
        })
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("attempting transaction rollback", failed.stderr)
        self.assertIn("activation quarantine durability failed", failed.stderr)
        transactions = self.uninstall_transactions()
        self.assertEqual(len(transactions), 1)
        self.assertEqual(
            json.loads((transactions[0] / "state.json").read_text())["phase"],
            "rollback-incomplete")
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())

        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_installed_exact()
        self.assertEqual(self.uninstall_transactions(), [])

    def test_uninstall_depmod_and_daemon_reload_failures_restore(self):
        self.assertEqual(self.invoke("install").returncode, 0)

        result = self.invoke(
            "uninstall", {"SWAPZ_FAKE_DEPMOD_FAIL_ONCE": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("attempting transaction rollback", result.stderr)
        self.assert_installed_exact()
        self.assertEqual(self.uninstall_transactions(), [])

        self.systemctl_fail_marker.unlink(missing_ok=True)
        result = self.invoke(
            "uninstall", {"SWAPZ_FAKE_SYSTEMCTL_FAIL_ONCE": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("attempting transaction rollback", result.stderr)
        self.assert_installed_exact()
        self.assertEqual(self.uninstall_transactions(), [])

        removed = self.invoke("uninstall")
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assert_absent()

    def test_interrupt_during_uninstall_rolls_back(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        env = dict(self.env, SWAPZ_FAKE_REMOVE_SLEEP="30")
        process = subprocess.Popen(
            ["bash", str(self.script), "uninstall", str(self.prefix)],
            cwd=self.repo_root, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if self.remove_sleep_marker.exists():
                break
            time.sleep(0.05)
        else:
            process.kill()
            self.fail("mock DKMS remove did not start")
        os.killpg(process.pid, signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=HANG_GUARD_SECONDS)
        self.assertEqual(process.returncode, 143, stdout + "\n" + stderr)
        self.assertIn("interruption", stderr)
        self.assert_installed_exact()
        self.assertEqual(self.uninstall_transactions(), [])

    def test_interrupted_uninstall_rollback_retains_verifiable_state(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        build_count = self.dkms_log.read_text().splitlines().count("build")
        env = dict(
            self.env,
            SWAPZ_FAKE_DEPMOD_FAIL_ONCE="1",
            SWAPZ_FAKE_BUILD_SLEEP="30",
        )
        process = subprocess.Popen(
            ["bash", str(self.script), "uninstall", str(self.prefix)],
            cwd=self.repo_root, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            lines = self.dkms_log.read_text().splitlines()
            if lines.count("build") > build_count:
                break
            time.sleep(0.05)
        else:
            process.kill()
            self.fail("uninstall rollback DKMS build did not start")

        os.killpg(process.pid, signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=HANG_GUARD_SECONDS)
        self.assertIn(
            process.returncode,
            (-signal.SIGTERM, 128 + signal.SIGTERM),
            stdout + "\n" + stderr)
        transactions = self.uninstall_transactions()
        self.assertEqual(len(transactions), 1)
        transaction = transactions[0]
        state_path = transaction / "state.json"
        self.assertEqual(state_path.stat().st_mode & 0o777, 0o600)
        state = json.loads(state_path.read_text())
        self.assertEqual(state["schema"], "swapz-package-uninstall-v1")
        self.assertEqual(state["phase"], "rollback-started")
        self.assertGreater(len(state["backup_files"]), 0)
        for entry in state["backup_files"]:
            backup = transaction / "backup" / entry["path"]
            self.assertTrue(backup.is_file())
            self.assertEqual(sha256(backup), entry["sha256"])

        # Rollback restores the CLI only after DKMS, the exact module, depmod,
        # the other package files and systemd reload are valid again.
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        blocked = self.invoke("install")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("incomplete package transaction retained", blocked.stderr)

    def test_installed_source_symlink_is_not_silently_accepted(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        source_version = (
            self.home / "usr/src" / ("swapz-" + VERSION) /
            "src/kernel/VERSION")
        source_version.unlink()
        source_version.symlink_to(ROOT / "src/kernel/VERSION")
        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("partial, foreign, or modified", result.stderr)
        self.assertTrue(source_version.is_symlink())
        self.assertNotEqual(self.invoke("uninstall").returncode, 0)

    def test_installed_userspace_digest_mismatch_is_not_silently_repaired(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        binary = self.prefix / "sbin/swapzctl"
        binary.write_bytes(b"tampered-userspace\n")
        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("partial, foreign, or modified", result.stderr)
        self.assertIn("artifact=installed_swapzctl check=sha256 provenance=installed_marker_unverified", result.stderr)
        self.assertIn(f"expected_sha256={hashlib.sha256(self.cli.read_bytes()).hexdigest()}", result.stderr)
        self.assertIn(f"observed_sha256={hashlib.sha256(binary.read_bytes()).hexdigest()}", result.stderr)
        self.assertNotIn(str(self.home), result.stderr)
        self.assertEqual(binary.read_bytes(), b"tampered-userspace\n")
        self.assertNotEqual(self.invoke("uninstall").returncode, 0)

    def test_failed_sha256sum_with_matching_stdout_refuses_provenance(self):
        # A producer failure must not become a matching checksum merely
        # because its stdout contains the expected digest.
        real_sha256sum = shutil.which("sha256sum")
        self.assertIsNotNone(real_sha256sum)
        self.tool("sha256sum", (
            "#!/usr/bin/env bash\n"
            "set -eu\n"
            'if [[ "$#" -eq 0 && "${SWAPZ_FAKE_HASH_STDIN_FAILURE:-0}" == 1 ]]; then\n'
            f'  "{real_sha256sum}"\n'
            "  exit 72\n"
            "fi\n"
            'if [[ "${1:-}" == -- ]]; then\n'
            '  artifact="${2:-}"\n'
            '  exact="${SWAPZ_FAKE_HASH_FAIL_FOR:-}"\n'
            '  contains="${SWAPZ_FAKE_HASH_FAIL_CONTAINS:-}"\n'
            '  if [[ -n "$exact" && "$artifact" == "$exact" ]] ||\n'
            '     [[ -n "$contains" && "$artifact" == *"$contains"* ]]; then\n'
            f'    "{real_sha256sum}" "$@"\n'
            "    exit 71\n"
            "  fi\n"
            "fi\n"
            f'exec "{real_sha256sum}" "$@"\n'
        ))

        qualified_failure = self.invoke(
            "install", {"SWAPZ_FAKE_HASH_FAIL_FOR": str(self.module)})
        self.assertNotEqual(qualified_failure.returncode, 0)
        self.assertIn(
            "artifact=qualified_dm-swapz.ko check=sha256 "
            "provenance=qualified_report", qualified_failure.stderr)
        self.assertIn(
            "observed_sha256=unavailable command_status=71",
            qualified_failure.stderr)
        self.assertIn(
            "next=inspect_qualification_and_artifact_bytes_read_only",
            qualified_failure.stderr)
        self.assertNotIn(str(self.home), qualified_failure.stderr)
        self.assert_absent()

        staged_failure = self.invoke(
            "install",
            {"SWAPZ_FAKE_HASH_FAIL_CONTAINS": "/stage/device-roundtrip"})
        self.assertNotEqual(staged_failure.returncode, 0)
        self.assertIn(
            "artifact=staged_roundtrip_oracle check=sha256 "
            "provenance=qualified_report", staged_failure.stderr)
        self.assertIn(
            "observed_sha256=unavailable command_status=71",
            staged_failure.stderr)
        self.assertIn(
            "next=inspect_qualification_and_artifact_bytes_read_only",
            staged_failure.stderr)
        self.assertNotIn(str(self.home), staged_failure.stderr)
        self.assert_absent()

        installed_oracle = self.prefix / "libexec/swapz/device-roundtrip"
        promoted_failure = self.invoke(
            "install", {"SWAPZ_FAKE_HASH_FAIL_FOR": str(installed_oracle)})
        self.assertNotEqual(promoted_failure.returncode, 0)
        self.assertIn(
            "artifact=installed_roundtrip_oracle check=sha256 "
            "provenance=qualified_report", promoted_failure.stderr)
        self.assertIn(
            "observed_sha256=unavailable command_status=71",
            promoted_failure.stderr)
        self.assertIn(
            "next=inspect_qualification_and_artifact_bytes_read_only",
            promoted_failure.stderr)
        self.assertNotIn(str(self.home), promoted_failure.stderr)
        self.assert_absent()

        installed = self.invoke("install")
        self.assertEqual(installed.returncode, 0, installed.stderr)
        installed_failure = self.invoke(
            "install",
            {"SWAPZ_FAKE_HASH_FAIL_FOR": str(self.installed_module)})
        self.assertNotEqual(installed_failure.returncode, 0)
        self.assertIn(
            "existing package is partial, foreign, or modified",
            installed_failure.stderr)
        self.assertIn(
            "artifact=installed_dm-swapz.ko check=sha256 "
            "provenance=installed_marker_unverified",
            installed_failure.stderr)
        self.assertIn(
            "observed_sha256=unavailable command_status=71",
            installed_failure.stderr)
        self.assertNotIn(str(self.home), installed_failure.stderr)
        self.assert_installed_exact()
        self.assertEqual(self.uninstall_transactions(), [])

        snapshot_key_failure = self.invoke(
            "uninstall", {"SWAPZ_FAKE_HASH_STDIN_FAILURE": "1"})
        self.assertNotEqual(snapshot_key_failure.returncode, 0)
        self.assertIn(
            "artifact=package_snapshot_path_key check=sha256 "
            "expected=successful_canonical_path_digest "
            "observed=producer_failed command_status=72",
            snapshot_key_failure.stderr)
        self.assertIn(
            "next=inspect_sha256sum_tool_read_only",
            snapshot_key_failure.stderr)
        self.assertNotIn(str(self.home), snapshot_key_failure.stderr)
        self.assert_installed_exact()
        self.assertEqual(self.uninstall_transactions(), [])

    def test_installed_digest_mismatch_is_not_silently_repaired(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        self.installed_module.write_bytes(b"tampered-installed-module\n")
        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("partial, foreign, or modified", result.stderr)
        self.assertIn("artifact=installed_dm-swapz.ko check=sha256 provenance=installed_marker_unverified", result.stderr)
        self.assertIn(f"expected_sha256={hashlib.sha256(self.module.read_bytes()).hexdigest()}", result.stderr)
        self.assertIn(f"observed_sha256={hashlib.sha256(self.installed_module.read_bytes()).hexdigest()}", result.stderr)
        self.assertNotIn(str(self.home), result.stderr)
        self.assertEqual(
            self.installed_module.read_bytes(),
            b"tampered-installed-module\n")
        self.assertNotEqual(self.invoke("uninstall").returncode, 0)

    def test_missing_installed_control_binary_reports_absent_artifact(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        (self.prefix / "sbin/swapzctl").unlink()
        result = self.invoke("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("partial, foreign, or modified", result.stderr)
        self.assertIn("artifact=installed_swapzctl check=sha256", result.stderr)
        self.assertIn("observed_sha256=missing_or_unsafe", result.stderr)
        self.assertIn("next=inspect_qualification_and_artifact_bytes_read_only", result.stderr)
        self.assertNotIn(str(self.home), result.stderr)

    def test_interrupt_during_dkms_build_rolls_back(self):
        env = dict(self.env, SWAPZ_FAKE_BUILD_SLEEP="30")
        process = subprocess.Popen(
            ["bash", str(self.script), "install", str(self.prefix)],
            cwd=self.repo_root, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if (self.dkms_log.exists() and
                    "build" in self.dkms_log.read_text().splitlines()):
                break
            time.sleep(0.05)
        else:
            process.kill()
            self.fail("mock DKMS build did not start")
        os.killpg(process.pid, signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=HANG_GUARD_SECONDS)
        self.assertEqual(process.returncode, 143, stdout + "\n" + stderr)
        self.assertIn("interruption", stderr)
        self.assert_absent()

    def test_interrupted_upgrade_rollback_retains_verifiable_state(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        build_count = self.dkms_log.read_text().splitlines().count("build")
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        environment = dict(
            self.env,
            SWAPZ_FAKE_FAIL_AT="build",
            SWAPZ_FAKE_BUILD_SLEEP="30",
        )
        process = subprocess.Popen(
            ["bash", str(self.script), "install", str(self.prefix)],
            cwd=self.repo_root, env=environment, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                lines = self.dkms_log.read_text().splitlines()
                if lines.count("build") >= build_count + 2:
                    break
                time.sleep(0.05)
            else:
                self.fail("upgrade rollback DKMS build did not start")

            transactions = list(
                (self.home / "transactions").glob("swapz-package.*"))
            self.assertEqual(len(transactions), 1)
            transaction = transactions[0]
            state = json.loads((transaction / "state.json").read_text())
            self.assertEqual(state["schema"], "swapz-package-install-v1")
            self.assertEqual(state["phase"], "rollback-started")

            os.killpg(process.pid, signal.SIGTERM)
            stdout, stderr = process.communicate(timeout=HANG_GUARD_SECONDS)
            self.assertIn(
                process.returncode,
                (-signal.SIGTERM, 128 + signal.SIGTERM),
                stdout + "\n" + stderr)
            self.assertFalse((self.prefix / "sbin/swapzctl").exists())
            for entry in state["backup_files"]:
                self.assertEqual(
                    sha256(transaction / "backup" / entry["path"]),
                    entry["sha256"])

            refused = self.invoke("install")
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("incomplete package transaction retained",
                          refused.stderr)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate(timeout=HANG_GUARD_SECONDS)

    def test_durability_walk_covers_its_filesystem_and_stops_there(self):
        installer = SCRIPT.read_text()
        body = installer.split("durable_package_paths() {", 1)[1].split(
            "<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
        recorder = (
            "import os, sys\n"
            "synced = []\n"
            "os.fsync = lambda fd: synced.append("
            "os.readlink(f'/proc/self/fd/{fd}'))\n"
            "exec(compile(sys.stdin.read(), 'walk', 'exec'))\n"
            "print('\\n'.join(synced))\n")
        for base in (Path("/dev/shm"), self.home):
            with tempfile.TemporaryDirectory(
                    dir=base, prefix="swapz-package-walk-") as directory:
                leaf = Path(directory).resolve() / "created/nested/file"
                leaf.parent.mkdir(parents=True)
                leaf.write_text("payload")
                missing = leaf.parent / "removed/below/entry"
                for path in (leaf, missing):
                    result = subprocess.run(
                        [sys.executable, "-c", recorder, str(path)],
                        input=body, text=True, capture_output=True,
                        timeout=HANG_GUARD_SECONDS, check=True)
                    ancestors = [
                        parent for parent in path.parents if parent.exists()]
                    device = ancestors[0].stat().st_dev
                    inside = []
                    for parent in ancestors:
                        if parent.stat().st_dev != device:
                            break
                        inside.append(str(parent))
                    expected = inside + ([str(path)] if path.exists() else [])
                    self.assertCountEqual(
                        result.stdout.split("\n")[:-1], expected)
                    self.assertIn(directory, inside)
                    if base == Path("/dev/shm"):
                        # tmpfs is mounted below devtmpfs and the root.
                        self.assertNotIn("/", expected)

    def test_dkms_remove_success_must_leave_no_registration_or_image(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        for flag, value in (
            ("SWAPZ_FAKE_REMOVE_KEEP_STATE", "1"),
            ("SWAPZ_FAKE_REMOVE_RETAIN_SUFFIX", ".zst"),
        ):
            with self.subTest(flag=flag):
                result = self.invoke("install", {flag: value})
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("DKMS removal left", result.stderr)
                transactions = list(
                    (self.home / "transactions").glob("swapz-package.*"))
                if transactions:
                    self.assertFalse((self.prefix / "sbin/swapzctl").exists())
                    blocked = self.invoke("uninstall")
                    self.assertIn("incomplete package transaction retained",
                                  blocked.stderr)
                    break
                self.assertTrue((self.prefix / "sbin/swapzctl").exists())

    def kill_at_durable_phase(
            self, action, phase, extra=None, *,
            checkpoint_timeout_seconds=DURABLE_CHECKPOINT_TIMEOUT_SECONDS):
        """SIGKILL is untrappable, so a durable phase must remain discoverable.

        This finite override is for slow committed-package fsync checkpoints;
        ordinary crash-injection tests retain the default shorter deadline.
        """
        if (type(checkpoint_timeout_seconds) is not int or
                not 0 < checkpoint_timeout_seconds <= 90):
            raise ValueError("invalid bounded checkpoint timeout")
        ready = self.home / "package-checkpoint.ready"
        ready.unlink(missing_ok=True)
        environment = dict(self.env, SWAPZ_TEST_PAUSE_AFTER=phase)
        if extra:
            environment.update(extra)
        process = subprocess.Popen(
            ["bash", str(self.script), action, str(self.prefix)],
            cwd=self.repo_root, env=environment, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            deadline = time.monotonic() + checkpoint_timeout_seconds
            while time.monotonic() < deadline and not ready.exists():
                if process.poll() is not None:
                    stdout, stderr = process.communicate(timeout=HANG_GUARD_SECONDS)
                    self.fail(f"checkpoint {phase} not reached: {stdout}\n{stderr}")
                time.sleep(0.025)
            self.assertTrue(ready.exists(), f"missing durable checkpoint {phase}")
            transactions = list(
                (self.home / "transactions").glob("swapz-*.*"))
            self.assertEqual(len(transactions), 1)
            state = json.loads((transactions[0] / "state.json").read_text())
            self.assertEqual(state["phase"], phase)
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate(timeout=HANG_GUARD_SECONDS)
            self.assertEqual(process.returncode, -signal.SIGKILL)
            return transactions[0]
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate(timeout=HANG_GUARD_SECONDS)

    def terminate_at_durable_phase(self, action, phase, before_signal=None):
        """SIGTERM after a durable checkpoint must preserve terminal authority."""
        ready = self.home / "package-checkpoint.ready"
        ready.unlink(missing_ok=True)
        environment = dict(self.env, SWAPZ_TEST_PAUSE_AFTER=phase)
        process = subprocess.Popen(
            ["bash", str(self.script), action, str(self.prefix)],
            cwd=self.repo_root, env=environment, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            deadline = (time.monotonic() +
                        DURABLE_CHECKPOINT_TIMEOUT_SECONDS)
            while time.monotonic() < deadline and not ready.exists():
                if process.poll() is not None:
                    stdout, stderr = process.communicate(timeout=HANG_GUARD_SECONDS)
                    self.fail(f"checkpoint {phase} not reached: {stdout}\n{stderr}")
                time.sleep(0.025)
            self.assertTrue(ready.exists(), f"missing durable checkpoint {phase}")
            transactions = list(
                (self.home / "transactions").glob("swapz-*.*"))
            self.assertEqual(len(transactions), 1)
            state = json.loads((transactions[0] / "state.json").read_text())
            self.assertEqual(state["phase"], phase)
            if before_signal is not None:
                before_signal()
            os.killpg(process.pid, signal.SIGTERM)
            stdout, stderr = process.communicate(timeout=HANG_GUARD_SECONDS)
            self.assertEqual(process.returncode, 143, stdout + "\n" + stderr)
            return transactions[0], stderr
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate(timeout=HANG_GUARD_SECONDS)

    def test_modified_committed_install_does_not_auto_rollback(self):
        transaction = self.kill_at_durable_phase("install", "committed")
        helper = self.prefix / "libexec/swapz/device-roundtrip"
        helper.write_bytes(b"tampered-after-commit\n")

        refused = self.invoke("recover")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("committed install is not exact", refused.stderr)
        self.assertIn("rollback not attempted", refused.stderr)
        self.assertNotIn("recovery previous package rollback failed",
                         refused.stderr)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertTrue(transaction.exists())

        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertIn("previous-state rollback succeeded", recovered.stdout)
        self.assert_absent()
        self.assertFalse(transaction.exists())

    def test_failed_committed_post_rename_fsync_quarantines_and_recovers(self):
        failed = self.invoke("install", {
            "SWAPZ_TEST_FAIL_TRANSACTION_AFTER_RENAME_PHASE": "committed",
        })
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("committed journal durability is uncertain", failed.stderr)
        self.assertIn("rollback not attempted", failed.stderr)
        self.assertNotIn("attempting transaction rollback", failed.stderr)
        self.assertNotIn(str(self.home), failed.stderr)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())

        transactions = list(
            (self.home / "transactions").glob("swapz-package.*"))
        self.assertEqual(len(transactions), 1)
        # The rename is visible, but the injected failure occurs before the
        # transaction-directory fsync that would make committed authoritative.
        self.assertEqual(
            json.loads((transactions[0] / "state.json").read_text())["phase"],
            "committed")

        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertIn("previous-state rollback succeeded", recovered.stdout)
        self.assert_absent()
        self.assertFalse(transactions[0].exists())

    def test_failed_committed_journal_write_retains_precommit_recovery(self):
        failed = self.invoke("install", {
            "SWAPZ_TEST_FAIL_TRANSACTION_PHASE": "committed",
        })
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("committed journal durability is uncertain", failed.stderr)
        self.assertIn("rollback not attempted", failed.stderr)
        self.assertNotIn("attempting transaction rollback", failed.stderr)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())

        transactions = list(
            (self.home / "transactions").glob("swapz-package.*"))
        self.assertEqual(len(transactions), 1)
        self.assertEqual(
            json.loads((transactions[0] / "state.json").read_text())["phase"],
            "cli-published")

        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_absent()
        self.assertFalse(transactions[0].exists())

    def test_sigterm_after_committed_phase_preserves_terminal_state(self):
        install_transaction, install_stderr = self.terminate_at_durable_phase(
            "install", "committed")
        self.assertIn("committed install verified", install_stderr)
        self.assertIn("rollback not attempted", install_stderr)
        self.assertNotIn("attempting transaction rollback", install_stderr)
        self.assert_installed_exact()
        self.assertTrue(install_transaction.exists())
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertFalse(install_transaction.exists())
        self.assert_installed_exact()

        uninstall_transaction, uninstall_stderr = self.terminate_at_durable_phase(
            "uninstall", "committed")
        self.assertIn("committed uninstall verified", uninstall_stderr)
        self.assertIn("rollback not attempted", uninstall_stderr)
        self.assertNotIn("attempting transaction rollback", uninstall_stderr)
        self.assert_absent()
        self.assertTrue(uninstall_transaction.exists())
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertFalse(uninstall_transaction.exists())
        self.assert_absent()

    def test_sigterm_after_committed_install_does_not_require_dkms_query(self):
        dkms = self.bin / "dkms"

        def make_dkms_temporarily_unavailable():
            dkms.chmod(0o644)

        try:
            transaction, stderr = self.terminate_at_durable_phase(
                "install", "committed", make_dkms_temporarily_unavailable)
        finally:
            dkms.chmod(0o755)

        self.assertIn("committed install verified", stderr)
        self.assertIn("rollback not attempted", stderr)
        self.assertNotIn("attempting transaction rollback", stderr)
        self.assert_installed_exact()
        self.assertTrue(transaction.exists())

        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertFalse(transaction.exists())
        self.assert_installed_exact()

    def test_sigkill_after_install_module_publication_retains_recovery_gate(self):
        transaction = self.kill_at_durable_phase("install", "module-promoted")
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertTrue((transaction / "state.json").exists())
        blocked = self.invoke("install")
        self.assertIn("incomplete package transaction retained", blocked.stderr)

    def test_sigkill_after_install_cli_publication_is_exact_but_journaled(self):
        transaction = self.kill_at_durable_phase("install", "cli-published")
        self.assert_installed_exact()
        self.assertTrue((transaction / "state.json").exists())
        blocked = self.invoke("uninstall")
        self.assertIn("incomplete package transaction retained", blocked.stderr)

    def test_sigkill_after_uninstall_backend_removal_retains_recovery_gate(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        transaction = self.kill_at_durable_phase("uninstall", "dkms-removed")
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertTrue((transaction / "backup/installed-module").exists())
        blocked = self.invoke("install")
        self.assertIn("incomplete package transaction retained", blocked.stderr)

    def test_sigkill_mid_upgrade_rollback_retains_recovery_gate(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        transaction = self.kill_at_durable_phase(
            "install", "rollback-backend-restored",
            {"SWAPZ_TEST_INSTALL_FAIL_AFTER": "dkms-removed"})
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertEqual(
            json.loads((transaction / "state.json").read_text())["phase"],
            "rollback-backend-restored")
        blocked = self.invoke("install")
        self.assertIn("incomplete package transaction retained", blocked.stderr)

    def test_sigkill_after_source_creation_retains_recovery_gate(self):
        transaction = self.kill_at_durable_phase("install", "source-created")
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertTrue((transaction / "state.json").exists())
        blocked = self.invoke("uninstall")
        self.assertIn("incomplete package transaction retained", blocked.stderr)

    def test_sigkill_after_upgrade_package_files_retains_recovery_gate(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        transaction = self.kill_at_durable_phase(
            "install", "package-files-published")
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertTrue((transaction / "state.json").exists())
        blocked = self.invoke("uninstall")
        self.assertIn("incomplete package transaction retained", blocked.stderr)

    def test_sigkill_after_uninstall_systemd_reload_retains_recovery_gate(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        transaction = self.kill_at_durable_phase(
            "uninstall", "systemd-reload-complete")
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertTrue((transaction / "state.json").exists())
        blocked = self.invoke("install")
        self.assertIn("incomplete package transaction retained", blocked.stderr)

    def test_sigkill_during_uninstall_rollback_files_restored_blocks_activation(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        transaction = self.kill_at_durable_phase(
            "uninstall", "rollback-files-restored",
            {"SWAPZ_TEST_UNINSTALL_FAIL_AFTER": "dkms-removed"})
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertTrue((transaction / "state.json").exists())
        blocked = self.invoke("install")
        self.assertIn("incomplete package transaction retained", blocked.stderr)

    def test_sigkill_during_upgrade_rollback_cli_restored_is_exact_and_journaled(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        old_cli = (self.prefix / "sbin/swapzctl").read_bytes()
        old_module = self.installed_module.read_bytes()
        self.module.write_bytes(b"replacement-qualified-module\n")
        self.write_report()
        transaction = self.kill_at_durable_phase(
            "install", "rollback-cli-restored",
            {"SWAPZ_TEST_INSTALL_FAIL_AFTER": "dkms-removed"})
        self.assertEqual((self.prefix / "sbin/swapzctl").read_bytes(), old_cli)
        self.assertEqual(self.installed_module.read_bytes(), old_module)
        self.assertTrue((transaction / "state.json").exists())
        blocked = self.invoke("uninstall")
        self.assertIn("incomplete package transaction retained", blocked.stderr)

    def test_sigkill_during_finalized_record_cleanup_preserves_committed_install(self):
        ready = self.home / "package-cleanup.ready"
        environment = dict(
            self.env,
            SWAPZ_TEST_PAUSE_TRANSACTION_CLEANUP="1",
        )
        process = subprocess.Popen(
            ["bash", str(self.script), "install", str(self.prefix)],
            cwd=self.repo_root, env=environment, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and not ready.exists():
                if process.poll() is not None:
                    stdout, stderr = process.communicate(timeout=HANG_GUARD_SECONDS)
                    self.fail(
                        "transaction cleanup checkpoint not reached: "
                        f"{stdout}\n{stderr}")
                time.sleep(0.025)
            self.assertTrue(ready.exists(), "missing transaction cleanup checkpoint")
            self.assert_installed_exact()
            self.assertEqual(
                list((self.home / "transactions").glob("swapz-package.*")), [])
            tombstones = list(
                (self.home / "transactions").glob(
                    ".finalized-swapz-package.*"))
            self.assertEqual(len(tombstones), 1)

            os.killpg(process.pid, signal.SIGKILL)
            process.communicate(timeout=HANG_GUARD_SECONDS)
            self.assertEqual(process.returncode, -signal.SIGKILL)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate(timeout=HANG_GUARD_SECONDS)

        self.assert_installed_exact()
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_installed_exact()
        self.assertEqual(
            list((self.home / "transactions").glob(
                ".finalized-swapz-package.*")), [])
        self.assertEqual(self.invoke("install").returncode, 0)

    def test_committed_record_cleanup_failure_preserves_verified_state(self):
        failed_install = self.invoke("install", {
            "SWAPZ_TEST_TRANSACTION_CLEANUP_FAILURE": "remove",
        })
        self.assertEqual(failed_install.returncode, 73, failed_install.stderr)
        self.assertIn("install committed and exact package verified",
                      failed_install.stderr)
        self.assert_installed_exact()
        install_transactions = list(
            (self.home / "transactions").glob("swapz-package.*"))
        self.assertEqual(len(install_transactions), 1)
        self.assertEqual(
            json.loads((install_transactions[0] / "state.json").read_text())["phase"],
            "committed")
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_installed_exact()
        self.assertFalse(install_transactions[0].exists())

        failed_uninstall = self.invoke("uninstall", {
            "SWAPZ_TEST_TRANSACTION_CLEANUP_FAILURE": "remove",
        })
        self.assertEqual(failed_uninstall.returncode, 73,
                         failed_uninstall.stderr)
        self.assertIn("uninstall committed and empty state verified",
                      failed_uninstall.stderr)
        self.assert_absent()
        uninstall_transactions = self.uninstall_transactions()
        self.assertEqual(len(uninstall_transactions), 1)
        self.assertEqual(
            json.loads((uninstall_transactions[0] / "state.json").read_text())["phase"],
            "committed")
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_absent()
        self.assertFalse(uninstall_transactions[0].exists())

    def test_rollback_record_cleanup_failure_keeps_exact_previous_install(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        failed = self.invoke("uninstall", {
            "SWAPZ_TEST_UNINSTALL_FAIL_AFTER": "dkms-removed",
            "SWAPZ_TEST_TRANSACTION_CLEANUP_FAILURE": "remove",
        })
        self.assertEqual(failed.returncode, 2, failed.stderr)
        self.assertIn("uninstall rollback succeeded", failed.stderr)
        self.assertIn("transaction-record cleanup failed", failed.stderr)
        self.assert_installed_exact()
        transactions = self.uninstall_transactions()
        self.assertEqual(len(transactions), 1)
        self.assertEqual(
            json.loads((transactions[0] / "state.json").read_text())["phase"],
            "rolled-back")
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_installed_exact()
        self.assertFalse(transactions[0].exists())

    def test_recover_reports_succeeded_rollback_if_final_record_cleanup_fails(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        transaction = self.kill_at_durable_phase(
            "uninstall", "dkms-removed")
        failed = self.invoke("recover", {
            "SWAPZ_TEST_TRANSACTION_CLEANUP_FAILURE": "remove",
        })
        self.assertEqual(failed.returncode, 73, failed.stderr)
        self.assertIn("rollback succeeded", failed.stderr)
        self.assertNotIn("rollback incomplete", failed.stderr)
        self.assert_installed_exact()
        self.assertTrue(transaction.exists())
        self.assertEqual(
            json.loads((transaction / "state.json").read_text())["phase"],
            "rolled-back")
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_installed_exact()
        self.assertFalse(transaction.exists())

    def test_recover_committed_install_cleanup_failure_preserves_activation(self):
        transaction = self.kill_at_durable_phase("install", "committed")
        failed = self.invoke("recover", {
            "SWAPZ_TEST_TRANSACTION_CLEANUP_FAILURE": "remove",
        })
        self.assertEqual(failed.returncode, 73, failed.stderr)
        self.assertIn("final state verified", failed.stderr)
        self.assertIn("rollback not attempted", failed.stderr)
        self.assertNotIn("rollback incomplete", failed.stderr)
        self.assert_installed_exact()
        self.assertTrue(transaction.exists())
        self.assertEqual(
            json.loads((transaction / "state.json").read_text())["phase"],
            "committed")
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_installed_exact()
        self.assertFalse(transaction.exists())

    def test_recover_committed_install_and_uninstall_after_sigkill(self):
        committed_install = self.kill_at_durable_phase("install", "committed")
        self.assertTrue(committed_install.exists())
        self.assert_installed_exact()
        self.assertIn("incomplete package transaction retained",
                      self.invoke("uninstall").stderr)
        restored = self.invoke("recover")
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertIn("rollback not attempted", restored.stdout)
        self.assert_installed_exact()
        self.assertFalse(committed_install.exists())
        self.assertEqual(self.invoke("recover").returncode, 0)

        committed_uninstall = self.kill_at_durable_phase(
            "uninstall", "committed")
        # A systemd unit filename contains a literal backslash; GNU sha256sum
        # emits its canonical escaped form in the backed-up binary manifest.
        binary_manifest = (
            committed_uninstall / "backup/source/.swapz-binaries.sha256"
        ).read_text()
        self.assertTrue(any(
            line.startswith("\\") and r"\\x2d" in line
            for line in binary_manifest.splitlines()))
        self.assert_absent()
        finished = self.invoke("recover")
        self.assertEqual(finished.returncode, 0, finished.stderr)
        self.assert_absent()
        self.assertFalse(committed_uninstall.exists())
        self.assertEqual(self.invoke("recover").returncode, 0)
        self.assertEqual(self.invoke("install").returncode, 0)

    def test_recover_committed_install_preflight_refusal_preserves_package(self):
        transaction = self.kill_at_durable_phase("install", "committed")
        original_cli = (self.prefix / "sbin/swapzctl").read_bytes()
        original_module = self.installed_module.read_bytes()
        remove_count = self.dkms_log.read_text().splitlines().count("remove")

        refused = self.invoke("recover", {
            "SWAPZ_FAKE_DKMS_OTHER_KERNEL": "6.13.0-standby"})
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("other-kernel", refused.stderr)
        self.assertIn("rollback not attempted", refused.stderr)
        self.assertNotIn(str(self.home), refused.stderr)
        self.assertTrue(transaction.exists())
        self.assertEqual(
            (self.prefix / "sbin/swapzctl").read_bytes(), original_cli)
        self.assertEqual(self.installed_module.read_bytes(), original_module)
        self.assertEqual(
            self.dkms_log.read_text().splitlines().count("remove"),
            remove_count)
        self.assert_installed_exact()

        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertFalse(transaction.exists())
        self.assert_installed_exact()

    def test_recover_malformed_committed_journal_still_quarantines_activation(self):
        transaction = self.kill_at_durable_phase("install", "committed")
        state_path = transaction / "state.json"
        state = json.loads(state_path.read_text())
        state["phase"] = "not-a-package-phase"
        state_path.write_text(
            json.dumps(state, sort_keys=True, separators=(",", ":")) + "\n")

        refused = self.invoke("recover")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("recovery snapshot verification failed", refused.stderr)
        self.assertTrue(transaction.exists())
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())

    def test_recover_rejects_type_coerced_and_duplicate_journal_fields(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        transaction = self.kill_at_durable_phase(
            "uninstall", "dkms-removed")
        state_path = transaction / "state.json"
        canonical_state = state_path.read_text()
        state = json.loads(canonical_state)
        self.assertTrue(state["backup_files"])

        metadata_entry = state["backup_files"][0]
        original_mode = metadata_entry["mode"]
        self.assertIs(type(original_mode), int)
        metadata_entry["mode"] = float(original_mode)
        self.assertEqual(metadata_entry["mode"], original_mode)
        state_path.write_text(
            json.dumps(state, sort_keys=True, separators=(",", ":")) + "\n")

        type_coerced = self.invoke("recover")
        self.assertNotEqual(type_coerced.returncode, 0)
        self.assertIn(
            "recovery snapshot verification failed", type_coerced.stderr)
        self.assertTrue(transaction.exists())
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())

        mode_token = f'"mode":{original_mode}'
        self.assertGreaterEqual(canonical_state.count(mode_token), 1)
        state_path.write_text(canonical_state.replace(
            mode_token, f'"mode":0,{mode_token}', 1))
        duplicate = self.invoke("recover")
        self.assertNotEqual(duplicate.returncode, 0)
        self.assertIn("recovery snapshot verification failed", duplicate.stderr)
        self.assertTrue(transaction.exists())
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())

        state_path.write_text(canonical_state)
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertFalse(transaction.exists())
        self.assert_installed_exact()

    def test_recover_partial_initial_install_and_compressed_module(self):
        transaction = self.kill_at_durable_phase("install", "source-created")
        blocked = self.invoke("install")
        self.assertIn("incomplete package transaction retained", blocked.stderr)
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_absent()
        self.assertFalse(transaction.exists())
        self.assertEqual(self.invoke("recover").returncode, 0)

        compressed = self.kill_at_durable_phase(
            "install", "dkms-installed",
            {"SWAPZ_FAKE_DKMS_MODULE_SUFFIX": ".zst"})
        self.assertTrue(Path(str(self.installed_module) + ".zst").exists())
        recovered = self.invoke(
            "recover", {"SWAPZ_FAKE_DKMS_MODULE_SUFFIX": ".zst"})
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_absent()
        self.assertFalse(Path(str(self.installed_module) + ".zst").exists())
        self.assertFalse(compressed.exists())

    def test_recover_rejects_rehashed_noncanonical_escaped_binary_manifest(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        transaction = self.kill_at_durable_phase("uninstall", "dkms-removed")
        manifest = transaction / "backup/source/.swapz-binaries.sha256"
        original = manifest.read_text()
        # A syntactically rehashed journal is not authority to change the
        # GNU checksum escaping or the prior package's destination identity.
        changed = original.replace(r"\\x2d", r"\x2d", 1)
        self.assertNotEqual(changed, original)
        manifest.write_text(changed)
        state_file = transaction / "state.json"
        state = json.loads(state_file.read_text())
        for entry in state["backup_files"]:
            if entry["path"] == "source/.swapz-binaries.sha256":
                entry["sha256"] = sha256(manifest)
                entry["size"] = manifest.stat().st_size
                break
        else:
            self.fail("recovery manifest absent from rollback journal")
        state_file.write_text(
            json.dumps(state, sort_keys=True, separators=(",", ":")) + "\n")
        refused = self.invoke("recover")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("noncanonical recovery binary manifest", refused.stderr)
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        self.assertTrue(transaction.exists())

    def test_recover_interrupted_upgrade_restores_original_provenance(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        original_cli = (self.prefix / "sbin/swapzctl").read_bytes()
        original_module = self.installed_module.read_bytes()
        self.module.write_bytes(b"new-qualified-upgrade-image\n")
        self.write_report()
        transaction = self.kill_at_durable_phase(
            "install", "package-files-published")
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertEqual((self.prefix / "sbin/swapzctl").read_bytes(),
                         original_cli)
        self.assertEqual(self.installed_module.read_bytes(), original_module)
        self.assertFalse(transaction.exists())
        self.assertEqual(self.invoke("recover").returncode, 0)
        upgraded = self.invoke("install")
        self.assertEqual(upgraded.returncode, 0, upgraded.stderr)
        self.assert_installed_exact()

    def test_recover_interrupted_uninstall_retries_partial_backend_failure(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        transaction = self.kill_at_durable_phase(
            "uninstall", "dkms-removed")
        failed = self.invoke("recover", {"SWAPZ_FAKE_FAIL_AT": "build"})
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("recovery previous package rollback failed",
                      failed.stderr)
        self.assertIn("rollback incomplete", failed.stderr)
        self.assertTrue(transaction.exists())
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_installed_exact()
        self.assertFalse(transaction.exists())
        self.assertEqual(self.invoke("recover").returncode, 0)

    def test_recover_sigkill_mid_upgrade_rollback_is_idempotent(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        original_cli = (self.prefix / "sbin/swapzctl").read_bytes()
        original_module = self.installed_module.read_bytes()
        self.module.write_bytes(b"new-qualified-upgrade-image\n")
        self.write_report()
        transaction = self.kill_at_durable_phase(
            "install", "rollback-cli-restored",
            {"SWAPZ_TEST_INSTALL_FAIL_AFTER": "dkms-removed"})
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertEqual((self.prefix / "sbin/swapzctl").read_bytes(),
                         original_cli)
        self.assertEqual(self.installed_module.read_bytes(), original_module)
        self.assertFalse(transaction.exists())
        self.assertEqual(self.invoke("recover").returncode, 0)

    def test_recover_rejects_rehashed_wrong_provenance_and_symlink(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        transaction = self.kill_at_durable_phase(
            "uninstall", "dkms-removed")
        owner = transaction / "backup/source/.swapz-owned"
        owner.write_text("swapz:foreign\n")
        state_file = transaction / "state.json"
        state = json.loads(state_file.read_text())
        for entry in state["backup_files"]:
            if entry["path"] == "source/.swapz-owned":
                entry["sha256"] = sha256(owner)
                entry["size"] = owner.stat().st_size
                break
        else:
            self.fail("journal is missing source ownership marker")
        state_file.write_text(
            json.dumps(state, sort_keys=True, separators=(",", ":")) + "\n")
        rejected = self.invoke("recover")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("recovery source, destination or binary provenance invalid",
                      rejected.stderr)
        self.assertTrue(transaction.exists())
        self.assertFalse((self.prefix / "sbin/swapzctl").exists())

        # A symlinked journal temp is never followed or removed in recovery.
        temp_file = transaction / "state.json.tmp"
        target = self.home / "outside-recovery"
        target.write_text("untouched\n")
        temp_file.symlink_to(target)
        rejected = self.invoke("recover")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("symlinked package transaction entry", rejected.stderr)
        self.assertEqual(target.read_text(), "untouched\n")
        self.assertTrue(transaction.exists())

    def test_recover_rejects_unsafe_orphan_cli_and_cleans_verified_one(self):
        transaction = self.kill_at_durable_phase("install", "publishing-cli")
        orphan = self.prefix / "sbin/.swapzctl.publish.$"
        orphan.write_bytes(self.cli.read_bytes())
        orphan.chmod(0o755)
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_absent()
        self.assertFalse(orphan.exists())
        self.assertFalse(transaction.exists())

        transaction = self.kill_at_durable_phase("install", "publishing-cli")
        outside = self.home / "foreign-file"
        outside.write_text("untouched\n")
        orphan.symlink_to(outside)
        refused = self.invoke("recover")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("temporary CLI provenance", refused.stderr)
        self.assertEqual(outside.read_text(), "untouched\n")
        self.assertTrue(transaction.exists())

    def test_recover_io_failures_retain_record_and_allow_exact_retry(self):
        # Four independent failure classes, without a cross-product of phases.
        for injected_error in ("enospc", "eio", "rename", "fsync"):
            with self.subTest(injected_error=injected_error):
                transaction = self.kill_at_durable_phase(
                    "install", "source-created")
                failed = self.invoke("recover", {
                    "SWAPZ_TEST_RECOVERY_IO_FAILURE": injected_error})
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("recovery", failed.stderr)
                self.assertTrue((transaction / "state.json").exists())
                self.assertFalse((self.prefix / "sbin/swapzctl").exists())
                retry = self.invoke("recover")
                self.assertEqual(retry.returncode, 0, retry.stderr)
                self.assert_absent()
                self.assertFalse(transaction.exists())
                self.assertEqual(self.invoke("recover").returncode, 0)

    def test_multikernel_dkms_and_compressed_variants_block_all_removals(self):
        other_kernel = "6.13.0-other"
        # Even a first install must not adopt a foreign DKMS registration.
        first = self.invoke("install", {
            "SWAPZ_FAKE_DKMS_OTHER_KERNEL": other_kernel})
        self.assertNotEqual(first.returncode, 0)
        self.assertIn("other-kernel", first.stderr)
        self.assertIn(
            "artifact=dkms_registration_scope check=all_kernel_status "
            "expected=current_kernel_only_or_added "
            "observed=other_kernel_or_ambiguous",
            first.stderr,
        )
        self.assert_absent()

        self.assertEqual(self.invoke("install").returncode, 0)
        self.module.write_bytes(b"new-qualified-upgrade-image\n")
        self.write_report()
        before = self.dkms_log.read_text().splitlines().count("remove")
        for action in ("install", "uninstall"):
            with self.subTest(action=action):
                refused = self.invoke(action, {
                    "SWAPZ_FAKE_DKMS_OTHER_KERNEL": other_kernel})
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("other-kernel", refused.stderr)
                self.assertIn(
                    "artifact=dkms_registration_scope check=all_kernel_status "
                    "expected=current_kernel_only_or_added "
                    "observed=other_kernel_or_ambiguous",
                    refused.stderr,
                )
                self.assertEqual(
                    self.dkms_log.read_text().splitlines().count("remove"),
                    before)
                self.assertTrue((self.prefix / "sbin/swapzctl").exists())

        other_directory = (
            self.home / "lib/modules" / other_kernel / "updates/dkms")
        other_directory.mkdir(parents=True)
        for suffix in ("", ".gz", ".xz", ".zst"):
            with self.subTest(suffix=suffix):
                image = other_directory / ("dm-swapz.ko" + suffix)
                image.write_bytes(b"other-kernel-image\n")
                refused = self.invoke("uninstall")
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("other-kernel DKMS module variants",
                              refused.stderr)
                self.assertIn(
                    "artifact=dkms_module_image_set check=other_kernel_absence "
                    "expected=no_other_kernel_module_images "
                    "observed=stale_or_foreign_image",
                    refused.stderr,
                )
                self.assertTrue(image.exists())
                self.assertEqual(
                    self.dkms_log.read_text().splitlines().count("remove"),
                    before)
                image.unlink()

    def test_recover_rejects_other_kernel_without_deleting_registration(self):
        self.assertEqual(self.invoke("install").returncode, 0)
        transaction = self.kill_at_durable_phase(
            "uninstall", "activation-files-removed")
        other_kernel = "6.13.0-standby"
        before = self.dkms_log.read_text().splitlines().count("remove")
        blocked = self.invoke("recover", {
            "SWAPZ_FAKE_DKMS_OTHER_KERNEL": other_kernel})
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("other-kernel", blocked.stderr)
        self.assertEqual(
            self.dkms_log.read_text().splitlines().count("remove"), before)
        self.assertTrue(transaction.exists())
        recovered = self.invoke("recover")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assert_installed_exact()

    def test_dkms_make_command_uses_staging_wrapper(self):
        output = subprocess.run(
            ["bash", "-c",
             'kernelver="$1"; source ./dkms.conf; '
             'printf "%s\\n%s\\n%s\\n" "${MAKE[0]}" "$CLEAN" '
             '"${BUILT_MODULE_LOCATION[0]}"',
             "_", self.kernel_release],
            cwd=self.repo_root, capture_output=True, text=True, check=True)
        make_command, clean_command, module_location = output.stdout.splitlines()
        expected_kdir = (
            f"/lib/modules/{self.kernel_release}/build")
        fixture_kdir = str(
            self.home / "lib/modules" / self.kernel_release / "build")
        make_command = make_command.replace(
            f"KDIR={expected_kdir}", f"KDIR={fixture_kdir}")
        clean_command = clean_command.replace(
            f"KDIR={expected_kdir}", f"KDIR={fixture_kdir}")
        for command in (make_command, clean_command):
            self.assertNotIn("KERNELRELEASE", command)
        self.assertEqual(module_location, "build/kernel/experimental")

        # DKMS substitutes its release assignment for a *leading* "make" only.
        # Apply that exact rule, then require the resulting command to select
        # the staging wrapper and emit the path DKMS is configured to collect.
        dkms_make_command = re.sub(
            r"\Amake", f"make -j4 KERNELRELEASE={self.kernel_release}",
            make_command)
        built = subprocess.run(
            ["bash", "-c", dkms_make_command], cwd=self.repo_root,
            env=self.env, capture_output=True, text=True)
        self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
        module = self.repo_root / module_location / "dm-swapz.ko"
        self.assertEqual(module.read_text(), "synthetic-dkms-module\n")

        cleaned = subprocess.run(
            ["bash", "-c", clean_command], cwd=self.repo_root,
            env=self.env, capture_output=True, text=True)
        self.assertEqual(cleaned.returncode, 0, cleaned.stdout + cleaned.stderr)
        self.assertFalse(module.exists())

    def test_dkms_config_tracks_changed_canonical_version(self):
        other = self.home / "synthetic-release"
        (other / "src/kernel").mkdir(parents=True)
        (other / "dkms.conf").write_bytes((ROOT / "dkms.conf").read_bytes())
        (other / "src/kernel/VERSION").write_text("3.0.0-alpha.99\n")
        run = subprocess.run(
            ["bash", "-c",
             'source "$1"; printf "%s" "$PACKAGE_VERSION"',
             "_", str(other / "dkms.conf")],
            cwd=self.home, capture_output=True, text=True, check=True)
        self.assertEqual(run.stdout, "3.0.0-alpha.99")


if __name__ == "__main__":
    unittest.main()
