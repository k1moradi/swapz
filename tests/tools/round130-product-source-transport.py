#!/usr/bin/env python3
"""Rootless transport of committed main history only; never runtime authority."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager

CHUNK = 16 * 1024 * 1024
MAX_CHUNKS = 64
MAX_OBJECTS = 2_000_000
MAX_CHECKOUT = 2 * 1024**3
MAX_MANIFEST = 64 * 1024
MAX_GIT_OUTPUT = 128 * 1024**2
MAX_GIT_MEMORY = 2 * 1024**3
TIMEOUT = 600
OID = re.compile(r'[0-9a-f]{40}\Z')
DIGEST = re.compile(r'[0-9a-f]{64}\Z')
ENV = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
ENV.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
           GIT_NO_REPLACE_OBJECTS='1', GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0',
           GIT_OPTIONAL_LOCKS='0', XDG_CONFIG_HOME='/nonexistent', LC_ALL='C')


class TransportError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise TransportError(reason)


def git(root, *args, file_limit=CHUNK * MAX_CHUNKS, **kwargs):
    def limits():
        for kind, bound in ((resource.RLIMIT_FSIZE, file_limit), (resource.RLIMIT_AS, MAX_GIT_MEMORY)):
            soft, hard = resource.getrlimit(kind)
            resource.setrlimit(kind, (min(bound, soft) if soft != resource.RLIM_INFINITY else bound, hard))

    kwargs.setdefault('stdout', subprocess.DEVNULL)
    result = subprocess.run(['git', '-C', str(root), '-c', 'core.hooksPath=/dev/null',
                             '-c', 'core.fsmonitor=false', *args], env=ENV,
                            stderr=subprocess.DEVNULL, timeout=TIMEOUT, check=False, preexec_fn=limits,
                            **kwargs)
    require(result.returncode == 0, 'git ' + args[0] + ' exit ' + str(result.returncode))
    return result.stdout


def read_git(root, *args):
    with tempfile.TemporaryFile(buffering=0) as output:
        git(root, *args, stdout=output, file_limit=MAX_GIT_OUTPUT)
        output.seek(0)
        return output.read(MAX_GIT_OUTPUT)


def expected_identity(commit, tree, pins):
    require(OID.fullmatch(commit) and OID.fullmatch(tree) and pins and
            all(OID.fullmatch(pin) for pin in pins) and len(set(pins)) == len(pins) <= 128, 'expected identity')


def identity(root, commit, tree, pins):
    expected_identity(commit, tree, pins)
    metadata = root / '.git'
    require(metadata.is_dir() and not metadata.is_symlink(), 'standalone checkout required')
    for name in ('shallow', 'commondir', 'objects/info/alternates', 'objects/info/http-alternates',
                 'info/grafts', 'info/sparse-checkout', 'worktrees'):
        require(not os.path.lexists(metadata / name), 'unsupported metadata: ' + name)
    require(not any((metadata / name).is_symlink() for name in ('objects', 'objects/info', 'objects/pack', 'config', 'index')),
            'linked metadata')
    require(not any((metadata / 'objects/pack').glob('*.promisor')), 'promisor objects')
    require(not read_git(root, 'for-each-ref', 'refs/replace'), 'replace refs')
    config = read_git(root, 'config', '--local', '--no-includes', '--name-only', '--list').lower().splitlines()
    require(not any(key.startswith((b'include', b'filter.', b'extensions.', b'core.sparse',
                                    b'index.sparse', b'core.worktree')) or key.endswith(b'.promisor')
                    or key.endswith(b'.partialclonefilter') for key in config), 'unsupported config')
    require(read_git(root, 'symbolic-ref', 'HEAD').strip() == b'refs/heads/main', 'not main')
    require(read_git(root, 'rev-parse', 'HEAD').strip().decode() == commit and
            read_git(root, 'rev-parse', 'HEAD^{tree}').strip().decode() == tree, 'source identity mismatch')
    require(read_git(root, 'rev-parse', '--show-object-format').strip() == b'sha1' and
            read_git(root, 'rev-parse', '--is-shallow-repository').strip() == b'false', 'incomplete history')
    require(all(row.startswith(b'H ') for row in read_git(root, 'ls-files', '-v', '-z').split(b'\0') if row),
            'hidden index entry')
    require(not read_git(root, 'status', '--porcelain', '--untracked-files=all', '--ignore-submodules=none'), 'dirty checkout')
    checkout_bound(root, commit, verify=True)
    history = set(read_git(root, 'rev-list', '--first-parent', commit).decode().splitlines())
    require(set(pins) <= history, 'missing first-parent pin')
    git(root, 'fsck', '--full', '--strict', '--no-reflogs', commit, stdout=subprocess.DEVNULL)
    count = len(read_git(root, 'rev-list', '--objects', '--no-object-names', commit).splitlines())
    require(0 < count <= MAX_OBJECTS, 'object count bound')
    return count


def checkout_bound(root, commit, verify=False):
    total = 0
    rows = read_git(root, 'ls-tree', '-rlz', commit).split(b'\0')
    for row in rows[:-1]:
        metadata, name = row.split(b'\t', 1)
        mode, kind, object_id, size = metadata.split()
        require(kind == b'blob' and mode in (b'100644', b'100755', b'120000'), 'unsupported tree entry')
        total += int(size)
        require(total <= MAX_CHECKOUT, 'checkout byte bound')
        if verify:
            path = root / os.fsdecode(name)
            info = path.lstat()
            if mode == b'120000':
                require(stat.S_ISLNK(info.st_mode), 'checkout symlink mismatch')
                data = os.fsencode(os.readlink(path))
                digest = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data)
            else:
                require(stat.S_ISREG(info.st_mode) and bool(info.st_mode & stat.S_IXUSR) == (mode == b'100755')
                        and info.st_size == int(size), 'checkout file mismatch')
                digest = hashlib.sha1(b'blob ' + size + b'\0')
                with path.open('rb') as stream:
                    while data := stream.read(CHUNK):
                        digest.update(data)
            require(digest.hexdigest().encode() == object_id, 'checkout content mismatch')
    require(len(rows) <= MAX_OBJECTS, 'checkout entry bound')


@contextmanager
def new_directory(destination):
    destination.mkdir(mode=0o700)  # Atomic refusal of any existing destination.
    try:
        yield
    except BaseException:
        shutil.rmtree(destination)
        raise


def sha(data):
    return hashlib.sha256(data).hexdigest()


def export(root, destination, commit, tree, pins):
    require(not destination.resolve().is_relative_to(root.resolve()), 'output inside source')
    count = identity(root, commit, tree, pins)
    checkout_bound(root, commit)
    with new_directory(destination), tempfile.TemporaryFile(buffering=0) as pack:
        git(root, 'pack-objects', '--revs', '--stdout', '--threads=1', '--window-memory=64m',
            input=(commit + '\n').encode(), stdout=pack)
        pack.seek(0)
        chunks, total, digest = [], 0, hashlib.sha256()
        while data := pack.read(CHUNK):
            require(len(chunks) < MAX_CHUNKS, 'pack byte bound')
            name = f'chunk-{len(chunks):02d}.packpart'
            (destination / name).write_bytes(data)
            chunks.append(dict(name=name, bytes=len(data), sha256=sha(data)))
            digest.update(data)
            total += len(data)
        require(total > 0, 'empty pack')
        require(identity(root, commit, tree, pins) == count, 'source changed')
        manifest = dict(schema=1, commit=commit, tree=tree, pins=pins, objects=count,
                        pack_bytes=total, pack_sha256=digest.hexdigest(), chunks=chunks)
        (destination / 'manifest.json').write_text(json.dumps(manifest, sort_keys=True) + '\n')
    return manifest


def regular_bytes(path, limit):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit, 'file size/type bound')
        data = stream.read(limit + 1)
        require(len(data) == info.st_size, 'file length changed')
        return data


def restore(source, destination, commit, tree, pins):
    expected_identity(commit, tree, pins)
    require(not destination.resolve().is_relative_to(source.resolve()), 'output inside transport')
    manifest = json.loads(regular_bytes(source / 'manifest.json', MAX_MANIFEST))
    require(manifest['schema'] == 1 and manifest['commit'] == commit and manifest['tree'] == tree and
            manifest['pins'] == pins, 'manifest identity')
    chunks = manifest['chunks']
    require(type(chunks) is list and type(manifest['pack_bytes']) is int and type(manifest['objects']) is int,
            'manifest types')
    require(0 < len(chunks) <= MAX_CHUNKS and 0 < manifest['pack_bytes'] <= CHUNK * MAX_CHUNKS and
            0 < manifest['objects'] <= MAX_OBJECTS and DIGEST.fullmatch(manifest['pack_sha256']), 'manifest bound')
    require(set(entry.name for entry in source.iterdir()) == {'manifest.json', *(f'chunk-{i:02d}.packpart' for i in range(len(chunks)))},
            'unexpected transport entries')
    with new_directory(destination), tempfile.TemporaryFile(buffering=0) as pack:
        digest, total = hashlib.sha256(), 0
        for index, item in enumerate(chunks):
            name = f'chunk-{index:02d}.packpart'
            require(item['name'] == name and type(item['bytes']) is int and 0 < item['bytes'] <= CHUNK and
                    (index == len(chunks) - 1 or item['bytes'] == CHUNK), 'chunk sequence or size')
            data = regular_bytes(source / name, CHUNK)
            require(len(data) == item['bytes'] and sha(data) == item['sha256'], 'chunk integrity: ' + name)
            pack.write(data)
            digest.update(data)
            total += len(data)
        require(total == manifest['pack_bytes'] and digest.hexdigest() == manifest['pack_sha256'], 'pack integrity')
        pack.seek(0)
        header = pack.read(12)
        require(len(header) == 12 and header[:4] == b'PACK' and
                int.from_bytes(header[8:], 'big') == manifest['objects'], 'pack object header')
        pack.seek(0)
        git(destination, 'init', '--quiet', '--template=', '--initial-branch=main', '--object-format=sha1')
        git(destination, 'index-pack', '--stdin', '--strict', stdin=pack, stdout=subprocess.DEVNULL)
        require(read_git(destination, 'rev-parse', commit + '^{tree}').strip().decode() == tree, 'restored tree mismatch')
        checkout_bound(destination, commit)
        git(destination, 'config', 'core.logAllRefUpdates', 'false')
        git(destination, 'update-ref', 'refs/heads/main', commit)
        git(destination, 'reset', '--hard', commit, stdout=subprocess.DEVNULL)
        count = identity(destination, commit, tree, pins)
        counts = dict(row.split(': ', 1) for row in read_git(destination, 'count-objects', '-v').decode().splitlines())
        require(count == manifest['objects'] == int(counts['in-pack']) and int(counts['count']) == 0,
                'reachable object census mismatch')
        require(read_git(destination, 'for-each-ref', '--format=%(refname)').strip() == b'refs/heads/main' and
                not read_git(destination, 'remote'), 'unexpected restored refs/remotes')
    return manifest


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('export', 'restore'))
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('commit')
    parser.add_argument('tree')
    parser.add_argument('pins', nargs='+')
    args = parser.parse_args()
    try:
        result = (export if args.mode == 'export' else restore)(args.source, args.destination, args.commit, args.tree, args.pins)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, OverflowError, subprocess.SubprocessError) as error:
        # Only our fixed failure reasons may be printed; never raw host paths or child stderr.
        reason = str(error)[:160] if isinstance(error, TransportError) else type(error).__name__
        print('PRODUCT_SOURCE_TRANSPORT_FIRST_ERROR', reason, file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
