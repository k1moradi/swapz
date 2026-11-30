#!/usr/bin/env python3
"""Real Git rootless fixtures; no product/runtime qualification."""
import importlib.util
import json
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('transport', Path(__file__).with_name('round130-product-source-transport.py'))
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class TransportTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        self.git('init', '-q', '--initial-branch=main', '--template=')
        self.git('config', 'user.name', 'fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        (self.repo / 'old').write_text('historical content\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'first')
        self.pin = self.git('rev-parse', 'HEAD').strip()
        (self.repo / 'old').unlink()
        (self.repo / 'script').write_text('#!/bin/sh\nexit 0\n')
        (self.repo / 'script').chmod(0o755)
        (self.repo / 'link').symlink_to('script')
        self.git('add', '-A')
        self.git('commit', '-qm', 'second')
        self.commit = self.git('rev-parse', 'HEAD').strip()
        self.tree = self.git('rev-parse', 'HEAD^{tree}').strip()
        self.pins = [self.pin]
        self.pack = self.base / 'transport'
        self.restored = self.base / 'restored'

    def git(self, *args, root=None):
        return subprocess.check_output(['git', '-C', str(root or self.repo), *args], env=tool.ENV).decode()

    def export(self):
        return tool.export(self.repo, self.pack, self.commit, self.tree, self.pins)

    def restore(self):
        return tool.restore(self.pack, self.restored, self.commit, self.tree, self.pins)

    def test_history_modes_no_config(self):
        self.git('remote', 'add', 'fixture', 'https://example.invalid/private')
        self.git('config', 'fixture.secret', 'not exported')
        unreachable = subprocess.check_output(['git', '-C', str(self.repo), 'hash-object', '-w', '--stdin'],
                                              input=b'unrelated private fixture', env=tool.ENV).decode().strip()
        (self.repo / '.git/info').mkdir(exist_ok=True)
        (self.repo / '.git/info/exclude').write_text('ignored-secret\n')
        (self.repo / 'ignored-secret').write_text('not exported')
        self.export()
        self.restore()
        self.assertFalse((self.restored / 'ignored-secret').exists())
        self.assertFalse((self.restored / '.git/logs').exists())
        self.assertNotEqual(subprocess.run(['git', '-C', str(self.restored), 'cat-file', '-e', unreachable],
                                           env=tool.ENV, stderr=subprocess.DEVNULL).returncode, 0)
        self.assertEqual(self.git('show', self.pin + ':old', root=self.restored), 'historical content\n')
        self.assertEqual(self.git('rev-list', '--objects', '--no-object-names', 'HEAD', root=self.restored),
                         self.git('rev-list', '--objects', '--no-object-names', 'HEAD'))
        self.assertTrue((self.restored / 'script').stat().st_mode & 0o100)
        self.assertEqual((self.restored / 'link').readlink(), Path('script'))
        self.assertEqual(self.git('remote', root=self.restored), '')
        self.assertNotIn('fixture.secret', self.git('config', '--local', '--list', root=self.restored))

    def test_dirty(self):
        (self.repo / 'script').write_text('dirty')
        with self.assertRaisesRegex(ValueError, 'dirty checkout'):
            self.export()
        self.assertFalse(self.pack.exists())

    def test_hidden(self):
        self.git('update-index', '--assume-unchanged', 'script')
        with self.assertRaisesRegex(ValueError, 'hidden index'):
            self.export()

    def test_missing_object(self):
        blob = self.git('rev-parse', self.pin + ':old').strip()
        (self.repo / '.git/objects' / blob[:2] / blob[2:]).unlink()
        with self.assertRaises(ValueError):
            self.export()
        self.assertFalse(self.pack.exists())

    def test_corrupt(self):
        self.export()
        chunk = self.pack / 'chunk-00.packpart'
        data = chunk.read_bytes()
        chunk.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        with self.assertRaisesRegex(ValueError, 'chunk integrity'):
            self.restore()
        self.assertFalse(self.restored.exists())

    def test_stale(self):
        self.export()
        self.commit = self.pin
        with self.assertRaisesRegex(ValueError, 'manifest identity'):
            self.restore()

    def test_existing_destination(self):
        self.export()
        self.restored.mkdir()
        sentinel = self.restored / 'keep'
        sentinel.write_text('unchanged')
        with self.assertRaises(FileExistsError):
            self.restore()
        self.assertEqual(sentinel.read_text(), 'unchanged')

    def test_oversize(self):
        self.export()
        path = self.pack / 'manifest.json'
        manifest = json.loads(path.read_text())
        manifest['pack_bytes'] = tool.CHUNK * tool.MAX_CHUNKS + 1
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'manifest bound'):
            self.restore()
        self.assertFalse(self.restored.exists())

    def test_missing_pin(self):
        self.pins = ['1' * 40]
        with self.assertRaisesRegex(ValueError, 'missing first-parent pin'):
            self.export()

    def test_alternate(self):
        (self.repo / '.git/objects/info/alternates').write_text('/invalid\n')
        with self.assertRaisesRegex(ValueError, 'alternate'):
            self.export()


    def test_multi_chunk(self):
        with patch.object(tool, 'CHUNK', 128), patch.object(tool, 'MAX_CHUNKS', 64):
            manifest = self.export()
            self.assertGreater(len(manifest['chunks']), 1)
            self.assertEqual(self.restore(), manifest)

    def test_skip_worktree(self):
        self.git('update-index', '--skip-worktree', 'script')
        with self.assertRaisesRegex(ValueError, 'hidden index'):
            self.export()

    def test_symlink_chunk(self):
        self.export()
        chunk = self.pack / 'chunk-00.packpart'
        other = self.base / 'other'
        chunk.rename(other)
        chunk.symlink_to(other)
        with self.assertRaises(OSError):
            self.restore()
        self.assertFalse(self.restored.exists())

    def test_pack_digest(self):
        self.export()
        path = self.pack / 'manifest.json'
        manifest = json.loads(path.read_text())
        manifest['pack_sha256'] = '0' * 64
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'pack integrity'):
            self.restore()
        self.assertFalse(self.restored.exists())

    def test_rehashed_corruption(self):
        self.export()
        path = self.pack / 'manifest.json'
        manifest = json.loads(path.read_text())
        chunk = self.pack / 'chunk-00.packpart'
        data = bytearray(chunk.read_bytes())
        data[-1] ^= 1
        chunk.write_bytes(data)
        manifest['chunks'][0]['sha256'] = manifest['pack_sha256'] = hashlib.sha256(data).hexdigest()
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'index-pack'):
            self.restore()
        self.assertFalse(self.restored.exists())

    def test_shallow(self):
        (self.repo / '.git/shallow').write_text(self.commit + '\n')
        with self.assertRaisesRegex(ValueError, 'shallow'):
            self.export()

    def test_promisor(self):
        (self.repo / '.git/objects/pack/fixture.promisor').touch()
        with self.assertRaisesRegex(ValueError, 'promisor'):
            self.export()

    def test_replace_ref(self):
        self.git('replace', self.commit, self.pin)
        with self.assertRaisesRegex(ValueError, 'replace refs'):
            self.export()

if __name__ == '__main__':
    unittest.main()
