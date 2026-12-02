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

PREVIOUS_REVIEWED_PINS = {
    'authority.c': '7f70fb2467b6ed1f0ee684ecd29451af6cc01799',
    'authority.h': '57cdc2b26052bbdeef6871aa1a71c3644f0d564a',
    'zswap-original-storage.c': 'cea91dda9c7810858292bd82e11f87354c79872a',
    'zswap-original-storage.h': 'b84f033abf2518399d025c8941302917018892d8',
    'zswap-original-extent.c': '533c7d29cafd34b8a1019a2ac2cc7805a081cf9d',
    'zswap-original-extent.h': '5664e6078f7186a7791ea16764f770b8f67d6626',
    'codec.c': '5797ed182bd2db4a24c525de7b58df431caa8c6d',
    'codec.h': 'da2bd466b5fdc30cf280e3426c754ca43e8dadda',
    'gc-cost.h': '2d317f1274ef36bdde157ff72acc26a9f7ae1e0e',
    'round128-packed-authority.c': '7b59cea9f7ee5c06bbad3e8f40ff267ee72f5356',
}
# Retain the historical reviewed inputs; qualify only the exact current postimages.
PINS = PREVIOUS_REVIEWED_PINS | {
    'authority.c': '50c12f856fa4c8f5028d4f0bdd42e804ceaac27c',
    'zswap-original-storage.c': 'e96523cec505a6d6e822e832f2dc5a5cea589c32',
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
PACKED_BASELINE_PASS = rb'PASS packed_authority checks=8549\n'
PACKED_BOUNDS_PASS = PACKED_BASELINE_PASS + rb'PASS packed_bounds checks=66 maximum=256\n'
PACKED_PASS = PACKED_BOUNDS_PASS + rb'PASS packed_transitions checks=132\n'
# Each whole-unit semantic mutant must fail after its preceding fixed marker.
# Neither an unsafe success nor sanitizer/compiler error qualifies as a kill.
BOUND_MUTANTS = (
    ('geometry_cap',
     'return authority->logical_pages &&\n\t       authority->logical_pages <= SWAPZ_SHARED_PACKED_MAX_LOGICAL_PAGES;',
     'return authority->logical_pages != 0U;', PACKED_BASELINE_PASS),
    ('issue_cap',
     'if (!shared_packed_geometry_bounded(a))\n\t\treturn -E2BIG;\n\ta->shared_unissued_sequence = 0U;',
     'if (!a->logical_pages)\n\t\treturn -E2BIG;\n\ta->shared_unissued_sequence = 0U;',
     PACKED_BASELINE_PASS),
    ('scan_cap',
     'if (!shared_packed_geometry_bounded(a))\n\t\treturn -E2BIG;\n\tif (!count || count >',
     'if (!a->logical_pages)\n\t\treturn -E2BIG;\n\tif (!count || count >',
     PACKED_BASELINE_PASS),
    ('direct_discard_proof',
     'a->live_records[old->start_block]);\n\t\tif (reference_error)\n\t\t\treturn reference_error;',
     'a->live_records[old->start_block]);\n\t\tif (reference_error && reference_error != -EUCLEAN)\n\t\t\treturn reference_error;',
     PACKED_BASELINE_PASS),
    ('ordinary_final_release_cap',
     'if ((target->state & SWAPZ_MAP_ORIGINAL) &&\n\t    !shared_packed_geometry_bounded(a))',
     'if ((target->state & SWAPZ_MAP_ORIGINAL) &&\n\t    !a->logical_pages)',
     PACKED_BASELINE_PASS),
    ('raw_nonfinal_alias',
     'a->live_records[old->start_block] == 1U ||\n#ifdef SWAPZ_SHARED_ORIGINAL_TEST\n\t     (old->state & SWAPZ_MAP_ORIGINAL)',
     'a->live_records[old->start_block] == 1U ||\n#ifdef SWAPZ_SHARED_ORIGINAL_TEST\n\t     0',
     PACKED_BOUNDS_PASS),
    ('compound_nonfinal_alias',
     'if (a->live_records[delta->start_block] != delta->references &&\n\t\t    !(release_map->state & SWAPZ_MAP_ORIGINAL))',
     'if (a->live_records[delta->start_block] != delta->references)', PACKED_BOUNDS_PASS),
)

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


def qualify_bound_mutants(compiler, work, environment):
    source = (work / 'authority.c').read_text()
    for name, old, new, expected_prefix in BOUND_MUTANTS:
        stage = compiler + '/transition/' + name
        if source.count(old) != 1 or old == new:
            raise QualificationFailure(stage, 'mutation_anchor', 1)
        (work / 'mutant.c').write_text(source.replace(old, new, 1))
        run([compiler, *FLAGS, *GUARDS, '-I.', 'mutant.c', *UNITS[1:], FIXTURE_NAME,
             '-o', 'mutant'], work, environment, stage + '/compile')
        try:
            run(['./mutant'], work, environment, stage + '/execute', PACKED_PASS)
        except QualificationFailure as failure:
            if (failure.status != 77 or not re.fullmatch(expected_prefix, failure.stdout) or
                    not re.fullmatch(rb'SEMANTIC_FAIL line=[1-9][0-9]* [^\n]+\n', failure.stderr)):
                raise
            print('PASS', stage, 'semantic_exit=77', safe_location(failure.stderr), flush=True)
        else:
            raise QualificationFailure(stage, 'surviving_mutant', 1)
    print(f'PASS {compiler} packed_semantic_mutants={len(BOUND_MUTANTS)}', flush=True)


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
            qualify_bound_mutants(cc, work, env)
            for report in work.glob('*.su'):
                report.unlink()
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
                    'self-test', PACKED_BASELINE_PASS) == b'PASS packed_authority checks=8549\n')
        require(run(child('print("PASS packed_authority checks=8549\\nPASS packed_bounds checks=66 maximum=256\\nPASS packed_transitions checks=132")'),
                    work, env, 'self-test', PACKED_PASS) ==
                b'PASS packed_authority checks=8549\nPASS packed_bounds checks=66 maximum=256\nPASS packed_transitions checks=132\n')
        reject(child('print("PASS packed_authority checks=8549\\nPASS packed_bounds checks=66 maximum=256")'),
               PACKED_PASS, 'semantic_output_mismatch', 1)
        reject(child('print("PASS packed_authority checks=8549\\nPASS packed_bounds checks=66 maximum=256\\nPASS packed_transitions checks=133")'),
               PACKED_PASS, 'semantic_output_mismatch', 1)
        require(run(child('pass'), work, env, 'self-test') == b'')
        reject(child('pass'), PACKED_BASELINE_PASS, 'semantic_output_mismatch', 1)
        reject(child('print("PASS packed_authority checks=1")'), PACKED_BASELINE_PASS, 'semantic_output_mismatch', 1)
        reject(child('print("PASS packed_authority checks=8549\\nextra")'), PACKED_BASELINE_PASS,
               'semantic_output_mismatch', 1)
        reject(child('print("PASS guard_off_RAW map=21 authority=3472")'), RAW_PASS,
               'semantic_output_mismatch', 1)
        reject(child('print("map=20 authority=0 owner=1888 storage=15696")'), SIZES_PASS,
               'semantic_output_mismatch', 1)
        failure = reject(child('import sys; sys.stderr.write("SEMANTIC_FAIL line=123 secret\\n"); sys.exit(77)'),
                         PACKED_BASELINE_PASS, 'child_failed', 77)
        require(safe_location(failure.stderr) == FIXTURE_NAME + ':123')
        name = preserve_failure(failure, work)
        require((work / name).stat().st_mode & 0o777 == 0o700)
        require((work / name / 'stderr.log').stat().st_mode & 0o777 == 0o600)
        require((work / name / 'stdout.log').stat().st_mode & 0o777 == 0o600)
        require((work / name / 'stderr.log').read_bytes() == failure.stderr)
        reject(child('import sys; print("PASS packed_authority checks=8549"); sys.stderr.write("warning\\n")'),
               PACKED_BASELINE_PASS, 'unexpected_stderr', 1)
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
