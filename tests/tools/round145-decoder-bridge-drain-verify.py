#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exact frozen-source bridge reader retirement and reported-put-error regression."""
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
TREE = 'a395df4090499df47f9457b3eb2392f174a66924'
PRIOR = 'tests/tools/round090-original-decoder-bridge-verify.py'
FIXTURE = ROOT / 'tests/runtime/native/fixtures/round145-decoder-bridge-drain.c'
HELPERS = {
    PRIOR: 'f4c3886121a691ea8824d44fb8f3a105018dfbf9',
    'tests/tools/current_source_qualification.py': '5f7c7fb19be35605d65b528401c80c591d194385',
}
FLAGS = ['-O1', '-g', '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined',
         '-fno-sanitize-recover=all', '-fno-omit-frame-pointer', '-fno-pie']
MUTANTS = (
    ('no_reader_count', '++bridge->active_reads;', 'result = 0;', 'independent_read'),
    ('ignore_put_failure', 'if (release_result)\n\t\tresult = -EIO;',
     'if (release_result)\n\t\tresult = 0;', 'read_result'),
    ('no_fault_latch', 'if (release_result)\n\t\tbridge->faulted = 1U;',
     'if (release_result)\n\t\tbridge->faulted = 0U;', 'fault_latch'),
    ('lose_reader_lease', 'if (release_result)\n\t\tresult = -EIO;',
     'if (release_result) {\n\t\tread_lease->owner = NULL;\n\t\tresult = -EIO;\n\t}', 'reader_pending'),
    ('forget_pending_token', 'token->release_pending = 1U;',
     'token->release_pending = 0U;', 'record_pending'),
    ('skip_live_token_preflight', 'if (bridge->tokens[index].active && !bridge->tokens[index].release_pending)',
     'if (bridge->tokens[index].active && !bridge->faulted)', 'live_token_busy'),
    ('skip_owner_preflight', 'if (bridge->active_tokens || bridge->owners[0].active_readers ||\n\t    bridge->owners[1].active_readers)',
     'if (bridge->active_tokens)', 'unaccounted_refusal'),
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def blob(data):
    return hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()


def run(command, expected=None):
    command = list(map(str, command))
    print('+', shlex.join(command), flush=True)
    result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=90,
                            env=os.environ | {'ASAN_OPTIONS': 'detect_leaks=1:halt_on_error=1',
                            'UBSAN_OPTIONS': 'halt_on_error=1:print_stacktrace=1'})
    print(result.stdout, end='', flush=True)
    print(result.stderr, end='', flush=True)
    print('exit', result.returncode, flush=True)
    if expected is None:
        require(result.returncode == 0 and not result.stderr, 'child failed')
    else:
        require(result.returncode == 77 and not result.stdout and re.fullmatch(
            rf'FIRST_ERROR agent7-bridge {expected} line=[0-9]+\n', result.stderr),
            'mutant not semantically killed: ' + expected)
    return result.stdout


def compile_one(cc, work, linux, prior, helpers, compressor, decoder):
    shim = prior['build_shim'](linux, work, helpers)
    staged = work / 'staged'
    staged.mkdir()
    (staged / 'lz4_compress.c').write_bytes(compressor)
    (staged / 'lz4_decompress.c').write_bytes(decoder)
    (staged / 'lz4defs.h').write_bytes((linux / 'lib/lz4/lz4defs.h').read_bytes())
    adapter = work / 'original-compressor.c'
    adapter.write_text(prior['COMPRESS_ADAPTER'])
    objects = []
    for source in (linux / 'lib/lzo/lzo1x_compress_safe.c', linux / 'lib/lzo/lzo1x_decompress_safe.c',
                   staged / 'lz4_compress.c', staged / 'lz4_decompress.c'):
        obj = work / (source.stem + '.o')
        run([cc, '-std=gnu11', *FLAGS, '-I', shim, '-DCONFIG_64BIT=1', '-c', source, '-o', obj])
        objects.append(obj)
    product = [helpers['compiler_standard'](cc), *FLAGS, '-Wpedantic', '-Wconversion', '-Wshadow',
               '-pthread', '-D_POSIX_C_SOURCE=200809L', '-include', 'stddef.h', '-I', shim, '-I', KERNEL]
    product += ['-D' + name + '=1' for name in (
        'SWAPZ_ZSWAP_IMPORT_HOST_TEST', 'SWAPZ_ZSWAP_IMPORT_ORIGINAL_LZO_HOST_TEST',
        'SWAPZ_ZSWAP_IMPORT_DECODER_HOST_TEST', 'SWAPZ_ORIGINAL_STORAGE_TEST',
        'SWAPZ_ORIGINAL_EXTENT_TEST', 'SWAPZ_ROUND066_IMPORT_DISK_TEST',
        'SWAPZ_ROUND067_IMPORT_DISK_PAYLOAD_TEST')]
    bridge = KERNEL / 'zswap-original-decoder-bridge.c'
    for source in (KERNEL / 'codec.c', KERNEL / 'zswap-import-decoder-owner.c',
                   KERNEL / 'zswap-original-decode.c', bridge, FIXTURE, adapter):
        obj = work / (source.stem + '.o')
        run([cc, *product, '-c', source, '-o', obj])
        objects.append(obj)

    # Unchanged allocator/extent/storage use their established R129 warning
    # profile; bridge, owner, decoder and fixture retain extra strict warnings.
    storage_flags = [flag for flag in product if flag not in ('-Wpedantic', '-Wconversion', '-Wshadow')]
    storage_flags += ['-Dcurrent=get_current()']
    for name in ('authority.c', 'zswap-original-storage.c', 'zswap-original-extent.c'):
        source = KERNEL / name
        obj = work / (source.stem + '.o')
        run([cc, *storage_flags, '-c', source, '-o', obj])
        objects.append(obj)

    def link(binary, units):
        run([cc, '-fsanitize=address,undefined', '-fno-pie', '-no-pie', *units,
             '-pthread', '-lcrypto', '-Wl,--wrap=swapz_original_decode',
             '-Wl,--wrap=swapz_zswap_import_decoder_owner_put', '-Wl,--wrap=pthread_mutex_lock', '-Wl,--wrap=pthread_cond_wait', '-o', binary])

    binary = work / 'baseline'
    link(binary, objects)
    verdict = run([binary])
    require(re.fullmatch(r'PASS round145 bridge_drain cases=12 checks=[1-9][0-9]* bridge_bytes=[1-9][0-9]* HOST_ONLY AUTH0\n',
                         verdict), 'baseline verdict')
    source = bridge.read_text()
    original = work / (bridge.stem + '.o')
    for name, before, after, expected in MUTANTS:
        require(source.count(before) == 1, 'mutation anchor: ' + name)
        mutated = work / (name + '.c')
        mutated.write_text(source.replace(before, after, 1))
        obj = mutated.with_suffix('.o')
        run([cc, *product, '-c', mutated, '-o', obj])
        binary = work / name
        link(binary, [obj if item == original else item for item in objects])
        run([binary], expected)
        print('PASS', cc, name, 'semantic_exit=77', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--linux-root', required=True, type=Path)
    args = parser.parse_args()
    linux = args.linux_root.resolve()
    for relative, expected in HELPERS.items():
        require(blob((ROOT / relative).read_bytes()) == expected, 'helper drift: ' + relative)
    from current_source_qualification import git
    head = git(ROOT, 'rev-parse', 'HEAD').decode().strip()
    require(git(ROOT, 'branch', '--show-current').strip() == b'main', 'local main required')
    git(ROOT, 'merge-base', '--is-ancestor', PIN, head)
    require(not git(ROOT, 'status', '--porcelain', '--untracked-files=all'), 'dirty checkout')
    require(git(ROOT, 'rev-parse', 'HEAD:src/kernel').decode().strip() == TREE, 'kernel tree drift')
    for entry in git(ROOT, 'ls-tree', '-rz', PIN, 'src/kernel').split(b'\0'):
        if not entry:
            continue
        metadata, path = entry.split(b'\t', 1)
        mode, kind, expected = metadata.decode().split()
        source = ROOT / path.decode()
        expected = REVIEWED_POSTIMAGES.get(path.decode(), expected)
        require(mode == '100644' and kind == 'blob' and source.is_file() and not source.is_symlink()
                and blob(source.read_bytes()) == expected, 'frozen working blob drift: ' + path.decode())
    os.environ['GITHUB_SHA'] = head
    bridge_runner = runpy.run_path(str(ROOT / PRIOR))
    _, prior = bridge_runner['load_reviewed_prior'](ROOT)
    bridge_runner['verify_linux'](linux, prior['ORIGINAL'])
    helpers = prior['verify_inputs'](linux)
    compressor, decoder = prior['stage_plan'](linux, helpers, {})
    print('source', head, 'kernel', TREE, 'Linux', prior['PIN'], flush=True)
    with tempfile.TemporaryDirectory(prefix='swapz-bridge-drain-') as temporary:
        for cc in ('gcc', 'clang'):
            work = Path(temporary) / cc
            work.mkdir()
            run([cc, '--version'])
            compile_one(cc, work, linux, prior, helpers, compressor, decoder)
    require(bridge_runner['bind_product'](ROOT) == head, 'source changed')
    bridge_runner['verify_linux'](linux, prior['ORIGINAL'])
    print('PASS round145 bridge drain HOST_ONLY AUTH0', flush=True)


if __name__ == '__main__':
    main()
