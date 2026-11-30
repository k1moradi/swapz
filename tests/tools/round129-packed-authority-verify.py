#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Rootless, exact-source packed qualification; never invokes kernel/device I/O."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time

PINS = {
    'authority.c': '9d69fd7b7982d487a95426a5efb4b9c91ad18213',
    'authority.h': 'a9d3250b40a41cfe1df895570d0dba146a9450b6',
    'zswap-original-storage.c': 'cea91dda9c7810858292bd82e11f87354c79872a',
    'zswap-original-storage.h': 'b84f033abf2518399d025c8941302917018892d8',
    'zswap-original-extent.c': '533c7d29cafd34b8a1019a2ac2cc7805a081cf9d',
    'zswap-original-extent.h': '5664e6078f7186a7791ea16764f770b8f67d6626',
    'codec.c': 'd920dcaac6f2b7de1334d4133770bd649719c66d',
    'codec.h': 'e89d316b9cf49f82df0b77648c1be1731607987d',
    'gc-cost.h': '2d317f1274ef36bdde157ff72acc26a9f7ae1e0e',
    'round128-packed-authority.c': '6c0a10faeb21d18047ef734a8e36cdae32bdba2e',
}
FLAGS = ['-std=c2x', '-O1', '-g', '-Wall', '-Wextra', '-Werror',
         '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
         '-fno-pie', '-no-pie', '-Dcurrent=get_current()', '-fstack-usage']
GUARDS = ['-D' + guard for guard in (
    'SWAPZ_ORIGINAL_STORAGE_TEST', 'SWAPZ_ORIGINAL_EXTENT_TEST',
    'SWAPZ_ROUND066_IMPORT_DISK_TEST', 'SWAPZ_ROUND067_IMPORT_DISK_PAYLOAD_TEST',
    'SWAPZ_SHARED_ORIGINAL_TEST')]
RAW = r'''#include "authority.h"
#include <stdio.h>
#include <string.h>
static struct swapz_authority authority;
static struct swapz_map maps[64];
static swapz_u16 live[2048];
static swapz_u8 classes[2048], page[SWAPZ_BLOCK_BYTES];
int main(void)
{
    swapz_u32 logical = 3U;
    struct swapz_tx tx;
    memset(page, 0x39, sizeof(page));
    if (swapz_authority_init(&authority, maps, live, classes, 64U, 2048U) ||
        swapz_stage(&authority, &logical, 1U, 1U, &tx) ||
        swapz_finish_raw(&authority, &tx, page, 1U, 0) ||
        swapz_verify_raw(&authority, logical, page) ||
        !maps[logical].raw || live[0] != 1U ||
        swapz_discard_page(&authority, logical) || live[0])
        return 1;
    printf("PASS guard_off_RAW map=%zu authority=%zu\n", sizeof(maps[0]), sizeof(authority));
    return 0;
}
'''
SIZES = r'''#include "zswap-original-storage.h"
#include <stdio.h>
int main(void)
{
    printf("map=%zu authority=%zu owner=%zu storage=%zu\n",
           sizeof(struct swapz_map), sizeof(struct swapz_authority),
           sizeof(struct swapz_shared_original_owner), sizeof(struct swapz_shared_storage));
    return 0;
}
'''


# Fixed semantic output, not merely an exit code: the source/fixture are pinned.
PACKED_PASS = rb'PASS packed_authority checks=8549\n'
SIZES_PASS = rb'map=20 authority=[1-9][0-9]* owner=[1-9][0-9]* storage=[1-9][0-9]*\n'
RAW_PASS = rb'PASS guard_off_RAW map=20 authority=[1-9][0-9]*\n'
FIXTURE_NAME = 'round128-packed-authority.c'
UNITS = ['authority.c', 'zswap-original-storage.c', 'zswap-original-extent.c', 'codec.c']


class QualificationFailure(Exception):
    def __init__(self, stage, reason, status, stdout=b'', stderr=b''):
        super().__init__(reason)
        self.stage, self.reason, self.status = stage, reason, status
        self.stdout, self.stderr = stdout or b'', stderr or b''


def git_blob(data):
    return hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()


def pinned_bytes(name, path, expected):
    try:
        data = path.read_bytes()
    except OSError as error:
        raise QualificationFailure('input/' + name, 'unreadable_source', 1,
                                   stderr=str(error).encode()) from error
    actual = git_blob(data)
    if actual != expected:
        raise QualificationFailure('input/' + name, 'blob_mismatch', 1,
                                   stderr=f'{actual} != {expected}\n'.encode())
    return data


def stop_child_group(child):
    # A compiler can have assembler/linker grandchildren. The private
    # session belongs only to this test, never to the caller or host jobs.
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return child.communicate()


def run(command, cwd, env, stage, expected=rb'', timeout=120):
    try:
        child = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, start_new_session=True)
    except OSError as error:
        status = 127 if isinstance(error, FileNotFoundError) else 126
        raise QualificationFailure(stage, 'launch_failed', status,
                                   stderr=str(error).encode()) from error
    with child:
        try:
            stdout, stderr = child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as error:
            stdout, stderr = stop_child_group(child)
            raise QualificationFailure(stage, 'timeout', 124, stdout, stderr) from error
        except BaseException:
            stop_child_group(child)
            raise
    if child.returncode:
        reason = 'signal' if child.returncode < 0 else 'child_failed'
        raise QualificationFailure(stage, reason, child.returncode, stdout, stderr)
    if stderr:
        raise QualificationFailure(stage, 'unexpected_stderr', 1, stdout, stderr)
    if expected is not None and not re.fullmatch(expected, stdout):
        raise QualificationFailure(stage, 'semantic_output_mismatch', 1, stdout, stderr)
    return stdout


def safe_location(stderr):
    # Report only known input names and numeric source positions, never raw
    # compiler diagnostics or arbitrary child text on the public console.
    semantic = re.search(rb'(?m)^SEMANTIC_FAIL line=([0-9]{1,9})\b', stderr)
    if semantic:
        return FIXTURE_NAME + ':' + semantic.group(1).decode()
    names = b'|'.join(re.escape(name.encode()) for name in (*PINS, 'raw.c', 'sizes.c'))
    location = re.search(rb'(?m)^(?:[^\n]*[/\\])?(' + names +
                         rb'):([0-9]{1,9})(?::([0-9]{1,9}))?:', stderr)
    if not location:
        return None
    return ':'.join(part.decode() for part in location.groups() if part is not None)


def preserve_failure(failure, parent):
    directory = Path(tempfile.mkdtemp(prefix='round129-packed-failure-', dir=parent))
    for name, payload in (('stdout.log', failure.stdout), ('stderr.log', failure.stderr)):
        descriptor = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'wb') as output:
            output.write(payload)
    return directory.name


def report_failure(failure, parent):
    location = safe_location(failure.stderr)
    print(f'ROUND129_PACKED_FIRST_ERROR stage={failure.stage} reason={failure.reason} '
          f'exit={failure.status}' + (f' source={location}' if location else ''),
          file=sys.stderr, flush=True)
    try:
        directory = preserve_failure(failure, parent)
    except OSError:
        print('Private failure log unavailable; qualification remains failed.', file=sys.stderr)
    else:
        print(f'Private diagnostic: {directory}/stderr.log; '
              f'{directory}/stdout.log. Repair first cause before another run.', file=sys.stderr)
    return 128 - failure.status if failure.status < 0 else failure.status


def qualify(args):
    env = dict(os.environ, ASAN_OPTIONS='detect_leaks=1:halt_on_error=1',
               UBSAN_OPTIONS='halt_on_error=1')
    with tempfile.TemporaryDirectory(prefix='swapz-packed-') as directory:
        work = Path(directory)
        for name, expected in PINS.items():
            path = args.fixture if name == FIXTURE_NAME else args.source_dir / name
            data = pinned_bytes(name, path, expected)
            print(name, expected, hashlib.sha256(data).hexdigest(), flush=True)
            (work / name).write_bytes(data)
        (work / 'raw.c').write_text(RAW)
        (work / 'sizes.c').write_text(SIZES)
        for cc in ('gcc', 'clang'):
            version = run([cc, '--version'], work, env, cc + '/version', expected=None)
            match = re.search(rb'\b[0-9]+\.[0-9]+\.[0-9]+\b', version.split(b'\n', 1)[0])
            if not match:
                raise QualificationFailure(cc + '/version', 'semantic_output_mismatch', 1, version)
            print(cc, match.group().decode(), flush=True)
            run([cc, *FLAGS, *GUARDS, '-I.', *UNITS, FIXTURE_NAME, '-o', 'integration'],
                work, env, cc + '/integration_compile')
            print(run(['./integration'], work, env, cc + '/integration_run', PACKED_PASS).decode(),
                  end='', flush=True)
            for report in sorted(work.glob('*.su')):
                for line in report.read_text().splitlines():
                    if any(name in line for name in ('shared_packed_records', 'shared_packed_reference_set',
                               'swapz_shared_storage_write_packed', 'swapz_shared_original_finish_packed')):
                        print('STACK', line, flush=True)
                report.unlink()
            run([cc, *FLAGS, *GUARDS, '-I.', 'sizes.c', '-o', 'sizes'],
                work, env, cc + '/sizes_compile')
            print(run(['./sizes'], work, env, cc + '/sizes_run', SIZES_PASS).decode(), end='', flush=True)
            run([cc, *FLAGS, '-I.', *UNITS, 'raw.c', '-o', 'raw'], work, env, cc + '/raw_compile')
            print(run(['./raw'], work, env, cc + '/raw_run', RAW_PASS).decode(), end='', flush=True)
    print('PASS round129 full-source host qualification (not native or physical)')


def self_test():
    # These real subprocesses test the verifier only, not the kernel sources.
    checks = 0

    def require(condition):
        nonlocal checks
        checks += 1
        if not condition:
            raise RuntimeError(f'verifier self-test check {checks} failed')

    with tempfile.TemporaryDirectory(prefix='swapz-packed-verifier-') as directory:
        work = Path(directory)
        env = os.environ.copy()

        def reject(command, expected, reason, status, timeout=5):
            try:
                run(command, work, env, 'self-test', expected, timeout)
            except QualificationFailure as failure:
                require(failure.reason == reason and failure.status == status)
                return failure
            raise RuntimeError('verifier accepted negative control')

        def child(code):
            return [sys.executable, '-c', code]

        require(run(child('print("PASS packed_authority checks=8549")'), work, env,
                    'self-test', PACKED_PASS) == b'PASS packed_authority checks=8549\n')
        require(run(child('pass'), work, env, 'self-test') == b'')
        reject(child('pass'), PACKED_PASS, 'semantic_output_mismatch', 1)
        reject(child('print("PASS packed_authority checks=1")'), PACKED_PASS, 'semantic_output_mismatch', 1)
        reject(child('print("PASS packed_authority checks=8549\\nextra")'), PACKED_PASS,
               'semantic_output_mismatch', 1)
        reject(child('print("PASS guard_off_RAW map=21 authority=3472")'), RAW_PASS,
               'semantic_output_mismatch', 1)
        reject(child('print("map=20 authority=0 owner=1888 storage=15696")'), SIZES_PASS,
               'semantic_output_mismatch', 1)
        failure = reject(child('import sys; sys.stderr.write("SEMANTIC_FAIL line=123 secret\\n"); sys.exit(77)'),
                         PACKED_PASS, 'child_failed', 77)
        require(safe_location(failure.stderr) == FIXTURE_NAME + ':123')
        name = preserve_failure(failure, work)
        require((work / name).stat().st_mode & 0o777 == 0o700)
        require((work / name / 'stderr.log').stat().st_mode & 0o777 == 0o600)
        require((work / name / 'stdout.log').stat().st_mode & 0o777 == 0o600)
        require((work / name / 'stderr.log').read_bytes() == failure.stderr)
        reject(child('import sys; print("PASS packed_authority checks=8549"); sys.stderr.write("warning\\n")'),
               PACKED_PASS, 'unexpected_stderr', 1)
        reject(child('import time; time.sleep(2)'), rb'', 'timeout', 124, timeout=0.1)
        started = time.monotonic()
        reject(child('import subprocess, sys; subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"]).wait()'),
               rb'', 'timeout', 124, timeout=0.2)
        require(time.monotonic() - started < 3.0)
        reject([str(work / 'missing')], rb'', 'launch_failed', 127)
        reject(child('import os, signal; os.kill(os.getpid(), signal.SIGTERM)'), rb'', 'signal', -15)
        require(safe_location(b'/private/path/authority.c:42:3: error: secret\n') == 'authority.c:42:3')
        require(safe_location(b'/private/path/unknown.c:42:3: error: secret\n') is None)
        path = work / 'source'
        data = b'abc\n'
        path.write_bytes(data)
        require(pinned_bytes('source', path, git_blob(data)) == data)
        for expected, reason in (('0' * 40, 'blob_mismatch'), (git_blob(data), 'unreadable_source')):
            if reason == 'unreadable_source':
                path.unlink()
            try:
                pinned_bytes('source', path, expected)
            except QualificationFailure as failure:
                require(failure.reason == reason and failure.status == 1)
            else:
                raise RuntimeError('verifier accepted invalid source')
    print(f'PASS verifier_self_test checks={checks} (not C qualification)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parents[2]
    parser.add_argument('--source-dir', type=Path, default=root / 'src/kernel')
    parser.add_argument('--fixture', type=Path,
                        default=root / 'tests/runtime/native/fixtures/round128-packed-authority.c')
    parser.add_argument('--self-test', action='store_true', help='test verifier only; no C compile')
    args = parser.parse_args()
    os.umask(0o077)
    if args.self_test:
        self_test()
        return 0
    try:
        qualify(args)
    except QualificationFailure as failure:
        return report_failure(failure, Path.cwd())
    except OSError as error:
        return report_failure(QualificationFailure('local_setup', 'io_failure', 1,
                                                    stderr=str(error).encode()), Path.cwd())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
