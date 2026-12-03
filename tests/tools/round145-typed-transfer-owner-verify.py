#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Frozen-source ordered-owner host regression; no native/device I/O."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
KERNEL = ROOT / 'src/kernel'
FIXTURE = ROOT / 'tests/runtime/native/fixtures/round145-typed-transfer-owner.c'
PIN = '9402f9cf359bc52d85caf10be183abadb5bf148b'
# R146 explicitly reviewed bridge postimages; frozen ancestor pins remain intact.
REVIEWED_POSTIMAGES = {
    # R148 reviewed host-only freshness and shared-decoder lifetime postimages.
    'src/kernel/zswap-reclaim-credits.h': 'b0e425393e82827f1fa8ed918b3733096e0caa6c',
    'src/kernel/zswap-original-decoder-shared.c': '8048ae20ce7a34eab8a7615f528217d3575f5ffa',
    'src/kernel/zswap-original-decoder-shared.h': 'eaf01b6a1a1f1e697c0557d303be7e6092b3f95a',
    'src/kernel/authority.c': '50c12f856fa4c8f5028d4f0bdd42e804ceaac27c',
    'src/kernel/dm-target.c': '6c464c26fec0c10119d658a012de8dcce121051e',
    'src/kernel/zswap-original-decoder-bridge.c': 'ddb6621e50075e24a0155060e570772e3cc48f96',
    'src/kernel/zswap-original-decoder-bridge.h': '02cb1952bcdbe4b88dd77af5a65d7382f6db2966',
    'src/kernel/zswap-original-storage.c': 'e96523cec505a6d6e822e832f2dc5a5cea589c32',
}
KERNEL_TREE = 'a395df4090499df47f9457b3eb2392f174a66924'
LINUX_PIN = 'c339f4010dea8b0d754f84ace70cd1b089878ef8'
PINS = {
    'tests/tools/round047-original-slot-incarnation-source-audit.py': '8bbf83a67b496c3ebcd4bb54211ed671e72a57cc',
    'tests/tools/round085-original-decode-verify.py': '72000c8702e4ebf9c1e19b52d69736e0c2b4affb',
    'tests/tools/current_source_qualification.py': '5f7c7fb19be35605d65b528401c80c591d194385',
    'tests/runtime/native/fixtures/round096-shared-storage-gated-decoder.c': '8b4d32092e335f444ee44b354f71ac39a210746c',
}
# Authenticate the imported helper before executing its module body.
_binding = ROOT / 'tests/tools/current_source_qualification.py'
_binding_bytes = _binding.read_bytes()
if hashlib.sha1(b'blob ' + str(len(_binding_bytes)).encode() + b'\0' + _binding_bytes).hexdigest() != PINS[str(_binding.relative_to(ROOT))]:
    raise RuntimeError('binding helper drift')
from current_source_qualification import git, blob, require

GUARDS = ['-D' + name for name in (
    'SWAPZ_ZSWAP_IMPORT_HOST_TEST', 'SWAPZ_ZSWAP_IMPORT_DECODER_HOST_TEST',
    'SWAPZ_ZSWAP_IMPORT_ORIGINAL_LZO_HOST_TEST', 'SWAPZ_ORIGINAL_STORAGE_TEST',
    'SWAPZ_ORIGINAL_EXTENT_TEST', 'SWAPZ_ROUND066_IMPORT_DISK_TEST',
    'SWAPZ_ROUND067_IMPORT_DISK_PAYLOAD_TEST', 'SWAPZ_SHARED_ORIGINAL_TEST',
    'SWAPZ_SHARED_STORAGE_DECODER_TEST', 'SWAPZ_ORIGINAL_DECODER_SHARED_TEST')]
UNITS = ('authority.c', 'codec.c', 'zswap-original-storage.c', 'zswap-original-extent.c',
         'zswap-original-storage-shared-decoder.c', 'zswap-import-decoder-owner.c',
         'zswap-original-decode.c', 'zswap-original-decoder-shared.c')
MUTANTS = (
    ('wrong_credit', 'credit == storage->transaction.sequence &&\n\t       credit == a->active_sequence &&',
     'storage->transaction.sequence == a->active_sequence &&', 'cancel_reserved(&storage.storage, credit + 1U)'),
    ('flush_failure', 'flushed = !error;', 'error = 0;\n\t\tflushed = 1;',
     'commit_reserved(&storage.storage, credit) == expected[failure]'),
    ('cancel_pending', 'lease = storage->pending_decoder;\n\tstorage->pending_decoder = NULL;\n\tstorage->ops.decoder_put',
     'lease = storage->pending_decoder;\n\tstorage->ops.decoder_put', '!storage.storage.pending_decoder'),
)
BASE = ['-O1', '-g', '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined',
        '-fno-sanitize-recover=all', '-fno-omit-frame-pointer', '-fno-pie']
ENV = os.environ | {'ASAN_OPTIONS': 'halt_on_error=1:detect_leaks=1',
                    'UBSAN_OPTIONS': 'halt_on_error=1:print_stacktrace=1'}


def run(command, *, mutant=None):
    command = list(map(str, command))
    print('+', shlex.join(command), flush=True)
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                            timeout=90, env=ENV)
    print(result.stdout, end='', flush=True)
    print(result.stderr, end='', flush=True)
    print('exit', result.returncode, flush=True)
    if mutant is None:
        require(result.returncode == 0 and not result.stderr, 'child failed')
    else:
        require(result.returncode == 77 and not result.stdout and
                re.fullmatch(r'SEMANTIC_FAIL line=[0-9]+ [^\n]+\n', result.stderr) and
                mutant in result.stderr, 'semantic mutant not killed')
    return result.stdout


def compile_and_run(cc, linux, work, previous, helpers):
    shim = previous['build_shim'](linux, work, helpers)
    staged = work / 'staged'
    staged.mkdir()
    for name, stage in (('lz4_compress.c', 'staged_bytes'),
                        ('lz4_decompress.c', 'staged_decoder_bytes')):
        (staged / name).write_bytes(previous[stage]((linux / 'lib/lz4' / name).read_bytes(), LINUX_PIN, ''))
    (staged / 'lz4defs.h').write_bytes((linux / 'lib/lz4/lz4defs.h').read_bytes())
    adapter = work / 'original-compressor.c'
    adapter.write_text(previous['COMPRESS_ADAPTER'])
    objects = []
    for source in (linux / 'lib/lzo/lzo1x_compress_safe.c', linux / 'lib/lzo/lzo1x_decompress_safe.c',
                   staged / 'lz4_compress.c', staged / 'lz4_decompress.c'):
        obj = work / (source.stem + '.o')
        run([cc, '-std=gnu11', *BASE, '-I', shim, '-DCONFIG_64BIT=1', '-c', source, '-o', obj])
        objects.append(obj)
    flags = ['-std=c2x', *BASE, '-pthread', '-Dcurrent=get_current()',
             '-D_POSIX_C_SOURCE=200809L', *GUARDS, '-I', shim, '-I', KERNEL]
    for source in (*(KERNEL / name for name in UNITS), FIXTURE, adapter):
        obj = work / (source.stem + '.o')
        run([cc, *flags, '-c', source, '-o', obj])
        objects.append(obj)
    def link(binary, units):
        run([cc, '-fsanitize=address,undefined', '-fno-pie', '-no-pie', *units,
             '-pthread', '-lcrypto', '-Wl,--wrap=swapz_zswap_import_decoder_owner_get',
             '-Wl,--wrap=swapz_zswap_import_decoder_owner_put', '-o', binary])
    binary = work / 'baseline'
    link(binary, objects)
    output = run([binary])
    lines = output.splitlines()
    require(len(lines) == 2 and all(re.fullmatch(
        rf'PASS typed_transfer codec={codec} checks=[1-9][0-9]* writes=[0-9]+ flushes=[0-9]+ reads=[0-9]+ leases=2/2 transient=[0-9]+/[0-9]+ AUTH0', line)
        for codec, line in enumerate(lines, 1)), 'baseline verdict inventory')
    source = (KERNEL / 'zswap-original-storage.c').read_text()
    original = work / 'zswap-original-storage.o'
    for name, before, after, expected in MUTANTS:
        require(source.count(before) == 1, 'mutation anchor ' + name)
        mutation = work / (name + '.c')
        mutation.write_text(source.replace(before, after, 1))
        obj = mutation.with_suffix('.o')
        run([cc, *flags, '-c', mutation, '-o', obj])
        binary = work / name
        link(binary, [obj if item == original else item for item in objects])
        run([binary], mutant=expected)
        print('PASS', cc, name, 'semantic_exit=77', flush=True)


def audit_swapoff(linux):
    audit = runpy.run_path(str(ROOT / 'tests/tools/round047-original-slot-incarnation-source-audit.py'))
    sources = {}
    for path, expected in audit['ORIGINAL_BLOBS'].items():
        data = (linux / path).read_bytes()
        require(blob(data) == expected, 'Linux source audit drift: ' + path)
        sources[path] = data.decode()
    audit['audit'](sources)
    body = audit['function_body'](sources['mm/swapfile.c'], 'SYSCALL_DEFINE1(swapoff,')
    markers = ('wait_for_allocation(p);', 'err = try_to_unuse(p->type);',
               'percpu_ref_kill(&p->users);', 'wait_for_completion(&p->comp);')
    audit['in_order'](body, 'pre_try_to_unuse', *markers)
    unuse = audit['function_body'](sources['mm/swapfile.c'], 'static int try_to_unuse(unsigned int type)')
    audit['in_order'](unuse, 'unuse_retry', 'if (swap_usage_in_pages(si)) {',
                      'if (!signal_pending(current))', 'goto retry;')
    mutant = body.replace(markers[1], 'ROUND145_UNUSE_PLACEHOLDER', 1).replace(
        markers[2], markers[1], 1).replace('ROUND145_UNUSE_PLACEHOLDER', markers[2], 1)
    try:
        audit['in_order'](mutant, 'pre_try_to_unuse', *markers)
    except audit['OriginalSlotAuditError']:
        print('PASS source-only swapoff drain order; hostile reorder rejected; NO_TRANSFERABLE_SLOT_LEASE', flush=True)
    else:
        raise RuntimeError('swapoff source mutation accepted')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--linux-root', type=Path, required=True)
    args = parser.parse_args()
    linux = args.linux_root.resolve()
    head = git(ROOT, 'rev-parse', 'HEAD').decode().strip()
    require(git(ROOT, 'branch', '--show-current').strip() == b'main', 'local main required')
    require(not git(ROOT, 'status', '--porcelain', '--untracked-files=all'), 'dirty checkout')
    git(ROOT, 'merge-base', '--is-ancestor', PIN, head)
    require(git(ROOT, 'rev-parse', 'HEAD:src/kernel').decode().strip() == KERNEL_TREE, 'frozen kernel tree drift')
    for entry in git(ROOT, 'ls-tree', '-rz', PIN, 'src/kernel').split(b'\0'):
        if not entry:
            continue
        metadata, path = entry.split(b'\t', 1)
        mode, kind, expected = metadata.decode().split()
        source = ROOT / path.decode()
        expected = REVIEWED_POSTIMAGES.get(path.decode(), expected)
        require(mode == '100644' and kind == 'blob' and source.is_file() and not source.is_symlink() and
                blob(source.read_bytes()) == expected, 'frozen working kernel blob drift: ' + path.decode())
    for path, expected in PINS.items():
        require(blob((ROOT / path).read_bytes()) == expected, 'helper drift: ' + path)
    require(git(linux, 'rev-parse', 'HEAD').decode().strip() == LINUX_PIN, 'Linux pin drift')
    require(not git(linux, 'status', '--porcelain', '--untracked-files=all'), 'dirty Linux')
    audit_swapoff(linux)
    os.environ['GITHUB_SHA'] = head
    previous = runpy.run_path(str(ROOT / 'tests/tools/round085-original-decode-verify.py'))
    helpers = previous['verify_inputs'](linux)
    print('source', head, 'kernel', KERNEL_TREE, 'Linux', LINUX_PIN, flush=True)
    with tempfile.TemporaryDirectory(prefix='swapz-typed-owner-') as temporary:
        for cc in ('gcc', 'clang'):
            directory = Path(temporary) / cc
            directory.mkdir()
            run([cc, '--version'])
            compile_and_run(cc, linux, directory, previous, helpers)
    print('PASS typed-transfer ordered-owner HOST_ONLY AUTH0', flush=True)


if __name__ == '__main__':
    main()
