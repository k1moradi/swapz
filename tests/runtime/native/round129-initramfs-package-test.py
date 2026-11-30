#!/usr/bin/env python3
"""Actual builder tests: Debian x86-64 host bytes, no payload execution."""
import copy
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

BUILDER = Path(__file__).resolve().parents[2] / "tools/round129-initramfs-package.py"
LIB = "lib/x86_64-linux-gnu/"
LOADER = "lib64/ld-linux-x86-64.so.2"
REAL_LOADER = LIB + "ld-linux-x86-64.so.2"
LIBC = LIB + "libc.so.6"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def readback(path):
    data = gzip.decompress(path.read_bytes())
    offset = 0
    entries = {}
    while offset < len(data):
        assert data[offset:offset + 6] == b"070701"
        fields = [int(data[offset + 6 + n * 8:offset + 14 + n * 8], 16) for n in range(13)]
        offset += 110
        name = data[offset:offset + fields[11] - 1].decode("ascii")
        assert data[offset + fields[11] - 1] == 0
        offset = (offset + fields[11] + 3) & ~3
        payload = data[offset:offset + fields[6]]
        offset = (offset + fields[6] + 3) & ~3
        assert fields[2:4] == [0, 0] and fields[5] == 0 and fields[7:11] == [0, 0, 0, 0]
        if name == "TRAILER!!!":
            assert offset == len(data)
            return entries
        assert name not in entries
        entries[name] = (fields[1], payload)
    raise AssertionError("missing trailer")


class Packaging(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "stage"
        self.root.mkdir()
        self.manifest = {"files": [], "packages": {}, "kernel_release": None}
        for package in ("coreutils", "dash", "libc6"):
            license_name = f"usr/share/doc/{package}/copyright"
            version = subprocess.check_output(["dpkg-query", "-W", "-f=${Version}", package], text=True).strip()
            self.manifest["packages"][package] = {"version": version, "license": license_name, "requires": [] if package == "libc6" else ["libc6"]}
            self.add_file(license_name, package, Path("/") / license_name, 0o644, [])
        self.add_file("bin/true", "coreutils", Path("/bin/true"), 0o755, [LOADER, LIBC])
        self.add_file("bin/dash", "dash", Path("/bin/dash"), 0o755, [LOADER, LIBC])
        self.add_file(LIBC, "libc6", Path("/") / LIBC, 0o755, [REAL_LOADER, LOADER])
        self.add_file(REAL_LOADER, "libc6", Path("/") / REAL_LOADER, 0o755, [])
        self.add_link("bin/sh", "dash", "dash")
        self.add_link(LOADER, "libc6", "../" + REAL_LOADER)

    def add_file(self, name, package, source, mode, deps):
        destination = self.root / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        data = destination.read_bytes()
        self.manifest["files"].append(dict(path=name, kind="file", mode=mode, size=len(data), sha256=sha(data), package=package, requires=deps))

    def add_link(self, name, package, target):
        destination = self.root / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.symlink_to(target)
        data = target.encode()
        self.manifest["files"].append(dict(path=name, kind="symlink", mode=0o777, size=len(data), sha256=sha(data), package=package, requires=[]))

    def entry(self, name):
        return next(item for item in self.manifest["files"] if item["path"] == name)

    def run_builder(self, expected=None, profile="fixture", wrong_manifest=False, output="archive.gz"):
        raw = json.dumps(self.manifest, sort_keys=True).encode()
        manifest = self.base / "manifest.json"
        manifest.write_bytes(raw)
        path = self.base / output
        process = subprocess.run([sys.executable, str(BUILDER), "--root", str(self.root), "--manifest", str(manifest), "--manifest-sha256", "0" * 64 if wrong_manifest else sha(raw), "--profile", profile, "--output", str(path)], capture_output=True, text=True, timeout=20)
        if expected is None:
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertIn("AUTH=0 RUNTIME=NO_GO", process.stdout)
            self.assertTrue(path.is_file())
        else:
            self.assertEqual(process.returncode, 2, process.stdout + process.stderr)
            self.assertIn(expected, process.stderr)
            self.assertFalse(path.exists())
        return path

    def test_actual_deterministic_archive(self):
        first = self.run_builder()
        self.manifest["files"].reverse()
        second = self.run_builder(output="second.gz")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        entries = readback(first)
        for item in self.manifest["files"]:
            mode, data = entries[item["path"]]
            self.assertEqual(sha(data), item["sha256"])
            self.assertEqual(stat.S_IMODE(mode), item["mode"])
        self.assertEqual(entries["init"][1], b"#!/bin/sh\n# Offline preparation only; no authenticated owner/loaded identity.\nexit 77\n")
        self.assertTrue(all(stat.S_ISREG(mode) or stat.S_ISLNK(mode) or stat.S_ISDIR(mode) for mode, _ in entries.values()))
        listing = subprocess.run(["cpio", "-it", "--quiet"], input=gzip.decompress(first.read_bytes()), capture_output=True, check=True, timeout=10)
        self.assertEqual(set(listing.stdout.decode().splitlines()), set(entries))
        print("archive_sha256=" + sha(first.read_bytes()) + " entries=" + str(len(entries)), flush=True)

    def test_duplicate(self):
        self.manifest["files"].append(copy.deepcopy(self.entry("bin/true")))
        self.run_builder("duplicate-path")

    def test_traversal(self):
        self.entry("bin/true")["path"] = "../true"
        self.run_builder("unsafe-path")

    def test_symlink_escape(self):
        self.add_link("bin/escape", "dash", "../../outside")
        self.run_builder("unsafe-path")

    def test_symlink_cycle(self):
        self.add_link("bin/cycle", "dash", "cycle")
        self.run_builder("symlink-cycle")

    def test_device_type(self):
        self.entry("bin/true")["kind"] = "block"
        self.run_builder("entry-kind-mode")

    def test_fifo(self):
        path = self.root / "bin/true"
        path.unlink()
        os.mkfifo(path)
        self.run_builder("not-regular-or-oversize")

    def test_oversize(self):
        self.entry("bin/true")["size"] = 64 * 1024 * 1024 + 1
        self.run_builder("size-bound")

    def test_missing_commands(self):
        self.run_builder("missing-commands:cc,dmsetup,modprobe", profile="lifecycle")

    def test_missing_loader(self):
        self.entry("bin/true")["requires"].remove(LOADER)
        self.run_builder("missing-loader")

    def test_missing_dependency(self):
        self.entry("bin/true")["requires"].append("lib/missing.so")
        self.run_builder("missing-dependency")

    def test_wrong_input_hash(self):
        self.entry("bin/true")["sha256"] = "0" * 64
        self.run_builder("input-hash:bin/true")

    def test_wrong_manifest_hash(self):
        self.run_builder("manifest-hash", wrong_manifest=True)

    def test_refuse_entrypoint(self):
        self.entry("bin/true")["path"] = "init"
        self.run_builder("unsafe-path")

    def test_parent_symlink(self):
        (self.root / "bin").rename(self.root / "actual-bin")
        (self.root / "bin").symlink_to("actual-bin")
        self.run_builder("NotADirectoryError")

    def test_missing_license(self):
        self.manifest["packages"]["dash"]["license"] = "missing-license"
        self.run_builder("missing-dependency")


class SignedReceipts(unittest.TestCase):
    index_name = "main/binary-amd64/Packages.xz"
    package_name = "pool/main/s/swapz-fixture/swapz-fixture_1.0_all.deb"

    @classmethod
    def setUpClass(cls):
        import lzma
        temporary = tempfile.TemporaryDirectory(prefix="swapz-signing-")
        cls.addClassCleanup(temporary.cleanup)
        base = Path(temporary.name)
        cls.home = base / "gnupg"
        cls.home.mkdir(mode=0o700)
        cls.addClassCleanup(subprocess.run, ["gpgconf", "--homedir", str(cls.home), "--kill", "gpg-agent"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        cls.gpg = ["gpg", "--homedir", str(cls.home), "--batch", "--no-tty", "--yes",
                   "--pinentry-mode", "loopback", "--passphrase", ""]
        subprocess.run(cls.gpg + ["--quick-generate-key", "Swapz Offline Fixture <fixture@example.invalid>",
                                  "ed25519", "sign", "0"], check=True, capture_output=True, timeout=20)
        cls.fixture = base / "receipt"
        cls.fixture.mkdir()
        (cls.fixture / "archive.gpg").write_bytes(subprocess.check_output(cls.gpg + ["--export"], timeout=10))
        package_root = base / "package"
        (package_root / "DEBIAN").mkdir(parents=True)
        # dpkg-deb requires a 0755..0775 control directory even under umask 077.
        (package_root / "DEBIAN").chmod(0o755)
        (package_root / "DEBIAN/control").write_text("Package: swapz-fixture\nVersion: 1.0\nArchitecture: all\n"
                                                    "Maintainer: Fixture <fixture@example.invalid>\nDescription: Harmless fixture\n")
        (package_root / "usr/share/swapz-fixture").mkdir(parents=True)
        (package_root / "usr/share/swapz-fixture/data").write_bytes(b"offline fixture\n")
        # The signed member and staged fixture declare the same exact mode.
        (package_root / "usr/share/swapz-fixture/data").chmod(0o644)
        (package_root / "usr/share/swapz-fixture/alias").symlink_to("data")
        package = cls.fixture / cls.package_name
        package.parent.mkdir(parents=True)
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(package_root), str(package)],
                       check=True, capture_output=True, timeout=20)
        data = package.read_bytes()
        cls.stanza = (f"Package: swapz-fixture\nVersion: 1.0\nArchitecture: all\nFilename: {cls.package_name}\n"
                      f"Size: {len(data)}\nSHA256: {sha(data)}\nDescription: Fixture\n continuation\n\n").encode()
        index = cls.fixture / cls.index_name
        index.parent.mkdir(parents=True)
        index.write_bytes(lzma.compress(cls.stanza))
        cls.write_release(cls.fixture, cls.index_name)
        cls.sign(cls.fixture)
        cls.receipt = {"schema": "swapz-debian-receipts-v1", "codename": "fixture",
                       "indexes": [cls.index_name], "packages": [{"name": "swapz-fixture", "version": "1.0",
                       "architecture": "all", "filename": cls.package_name}]}
        (cls.fixture / "receipt.json").write_bytes(json.dumps(cls.receipt, sort_keys=True).encode())
        cls.pins = {name: sha((cls.fixture / filename).read_bytes()) for name, filename in
                    (("receipt", "receipt.json"), ("release", "Release"), ("keyring", "archive.gpg"))}
        print("signed_fixture_package_sha256=" + sha(data), flush=True)

    @classmethod
    def write_release(cls, root, name):
        data = (root / name).read_bytes()
        (root / "Release").write_text("Origin: Swapz Synthetic Test\nCodename: fixture\nArchitectures: amd64 all\n"
                                      f"SHA256:\n {sha(data)} {len(data)} {name}\n")

    @classmethod
    def sign(cls, root):
        subprocess.run(cls.gpg + ["--output", str(root / "Release.gpg"), "--detach-sign", str(root / "Release")],
                       check=True, capture_output=True, timeout=10)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "receipt"
        shutil.copytree(self.fixture, self.root)
        self.manifest = copy.deepcopy(self.receipt)
        self.expected = dict(self.pins)

    def repin_manifest(self):
        raw = json.dumps(self.manifest, sort_keys=True).encode()
        (self.root / "receipt.json").write_bytes(raw)
        self.expected["receipt"] = sha(raw)

    def repin_release(self):
        self.sign(self.root)
        self.expected["release"] = sha((self.root / "Release").read_bytes())

    def replace_index(self, raw):
        import lzma
        (self.root / self.index_name).write_bytes(lzma.compress(raw))
        self.write_release(self.root, self.index_name)
        self.repin_release()

    def verify(self, reason=None):
        args = [sys.executable, str(BUILDER), "--verify-receipts", "--root", str(self.root)]
        for name, value in self.expected.items():
            args.extend(["--" + name + "-sha256", value])
        result = subprocess.run(args, capture_output=True, text=True, timeout=20)
        if reason is None:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "INITRAMFS_RECEIPTS_VERIFIED=1 PAYLOAD_UNQUALIFIED=1 AUTH=0 RUNTIME=NO_GO")
        else:
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("INITRAMFS_RECEIPTS_BLOCKED=" + reason, result.stderr)
            self.assertEqual(result.stdout, "")

    def test_signed_chain(self):
        self.verify()

    def test_signed_raw_index(self):
        name = self.index_name.removesuffix(".xz")
        (self.root / name).write_bytes(self.stanza)
        self.manifest["indexes"] = [name]
        self.repin_manifest()
        self.write_release(self.root, name)
        self.repin_release()
        self.verify()

    def test_manifest_pin(self):
        self.expected["receipt"] = "0" * 64
        self.verify("receipt-manifest-hash")

    def test_release_pin(self):
        self.expected["release"] = "0" * 64
        self.verify("release-hash")

    def test_keyring_pin(self):
        self.expected["keyring"] = "0" * 64
        self.verify("keyring-hash")

    def test_bad_signature_with_recomputed_pin(self):
        path = self.root / "Release"
        path.write_bytes(path.read_bytes() + b"Label: Tampered\n")
        self.expected["release"] = sha(path.read_bytes())
        self.verify("release-signature")

    def test_wrong_codename(self):
        self.manifest["codename"] = "other"
        self.repin_manifest()
        self.verify("release-identity")

    def test_tampered_index(self):
        path = self.root / self.index_name
        raw = bytearray(path.read_bytes())
        raw[-1] ^= 1
        path.write_bytes(raw)
        self.verify("receipt-bytes:" + self.index_name)

    def test_tampered_package(self):
        path = self.root / self.package_name
        raw = bytearray(path.read_bytes())
        raw[-1] ^= 1
        path.write_bytes(raw)
        self.verify("receipt-bytes:" + self.package_name)

    def test_duplicate_package(self):
        self.replace_index(self.stanza + self.stanza)
        self.verify("index-duplicate-package")

    def test_duplicate_control_field(self):
        self.replace_index(self.stanza.replace(b"Version: 1.0\n", b"Version: 1.0\nversion: 1.0\n"))
        self.verify("control-field")

    def test_version_absent(self):
        self.manifest["packages"][0]["version"] = "2.0"
        self.repin_manifest()
        self.verify("index-missing-package")

    def test_path_traversal(self):
        self.manifest["packages"][0]["filename"] = "pool/../outside.deb"
        self.repin_manifest()
        self.verify("receipt-path")

    def test_wrong_filename(self):
        self.manifest["packages"][0]["filename"] = "pool/other.deb"
        self.repin_manifest()
        self.verify("index-package-filename")

    def test_signed_trailing_xz_stream(self):
        import lzma
        path = self.root / self.index_name
        path.write_bytes(path.read_bytes() + lzma.compress(b"extra"))
        self.write_release(self.root, self.index_name)
        self.repin_release()
        self.verify("index-xz-bound-or-trailing")

    def test_symlink_package(self):
        path = self.root / self.package_name
        actual = path.with_suffix(".original")
        path.rename(actual)
        path.symlink_to(actual.name)
        self.verify("not-regular-or-oversize")


    def member_stage(self):
        stage = self.root.parent / "stage"
        name = "usr/share/swapz-fixture/data"
        alias = "usr/share/swapz-fixture/alias"
        (stage / name).parent.mkdir(parents=True)
        (stage / name).write_bytes(b"offline fixture\n")
        (stage / name).chmod(0o644)
        (stage / alias).symlink_to("data")
        manifest = {"files": [
            dict(path=name, kind="file", mode=0o644, size=16, sha256=sha(b"offline fixture\n"),
                 package="swapz-fixture", requires=[]),
            dict(path=alias, kind="symlink", mode=0o777, size=4, sha256=sha(b"data"),
                 package="swapz-fixture", requires=[])],
            "packages": {"swapz-fixture": {"version": "1.0", "license": name, "requires": []}},
            "kernel_release": None}
        return stage, manifest

    def verify_members(self, stage, manifest, reason=None, wrong_pin=False, elf_fixture=False, script_fixture=False):
        path = self.root.parent / "stage.json"
        raw = json.dumps(manifest, sort_keys=True).encode()
        path.write_bytes(raw)
        args = [sys.executable, str(BUILDER), "--verify-receipts", "--root", str(self.root),
                "--stage-root", str(stage), "--stage-manifest", str(path),
                "--stage-manifest-sha256", "0" * 64 if wrong_pin else sha(raw)]
        if elf_fixture:
            args.append("--fixture-elf-members")
        if script_fixture:
            args.append("--fixture-script-members")
        for name, value in self.expected.items():
            args.extend(["--" + name + "-sha256", value])
        result = subprocess.run(args, capture_output=True, text=True, timeout=40)
        if reason is None:
            self.assertEqual(result.returncode, 0, result.stderr)
            fixture_marker = " ELF_STATIC_FIXTURE=1" if elf_fixture else ""
            if script_fixture:
                fixture_marker += " SCRIPT_STATIC_FIXTURE=1"
            self.assertEqual(result.stdout.strip(), f"INITRAMFS_MEMBERS_VERIFIED={len(manifest['files'])} RECEIPTS_VERIFIED=1{fixture_marker} DEPENDENCY_CLOSURE_UNQUALIFIED=1 AUTH=0 RUNTIME=NO_GO")
        else:
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("INITRAMFS_RECEIPTS_BLOCKED=" + reason, result.stderr)
            self.assertEqual(result.stdout, "")

    def test_member_signed_chain(self):
        self.verify_members(*self.member_stage())

    def test_member_staged_bytes(self):
        stage, manifest = self.member_stage()
        (stage / manifest["files"][0]["path"]).write_bytes(b"changed fixture\n")
        self.verify_members(stage, manifest, "stage-member-bytes")

    def test_member_recomputed_manifest(self):
        stage, manifest = self.member_stage()
        (stage / manifest["files"][0]["path"]).write_bytes(b"changed fixture\n")
        manifest["files"][0]["sha256"] = sha(b"changed fixture\n")
        self.verify_members(stage, manifest, "stage-member-mismatch")

    def test_member_missing(self):
        stage, manifest = self.member_stage()
        manifest["files"][0]["path"] = "usr/share/swapz-fixture/missing"
        self.verify_members(stage, manifest, "stage-member-missing")

    def test_member_unknown_owner(self):
        stage, manifest = self.member_stage()
        manifest["files"][0]["package"] = "untrusted"
        self.verify_members(stage, manifest, "stage-member-mismatch")

    def test_member_manifest_pin(self):
        self.verify_members(*self.member_stage(), "stage-manifest-hash", wrong_pin=True)

    def test_member_hardlink_substitution(self):
        stage, manifest = self.member_stage()
        os.link(stage / manifest["files"][0]["path"], stage / "extra")
        self.verify_members(stage, manifest, "stage-mode-or-hardlink")

    def test_member_symlink_substitution(self):
        stage, manifest = self.member_stage()
        alias = stage / manifest["files"][1]["path"]
        alias.unlink()
        alias.symlink_to("else")
        self.verify_members(stage, manifest, "stage-member-bytes")

    def test_member_link_type_substitution(self):
        stage, manifest = self.member_stage()
        alias = stage / manifest["files"][1]["path"]
        alias.unlink()
        alias.write_bytes(b"data")
        self.verify_members(stage, manifest, "stage-mode-or-hardlink")

    def test_member_dependency_refusal(self):
        self.replace_index(self.stanza.rstrip(b"\n") + b"\nDepends: libc6\n\n")
        self.verify_members(*self.member_stage(), "package-dependencies-unqualified")

    def test_member_declared_dependency_missing(self):
        stage, manifest = self.member_stage()
        manifest["files"][0]["requires"] = ["usr/share/missing"]
        self.verify_members(stage, manifest, "missing-dependency")

    def test_member_signed_package_mutation(self):
        stage, manifest = self.member_stage()
        path = self.root / self.package_name
        data = bytearray(path.read_bytes())
        data[-1] ^= 1
        path.write_bytes(data)
        self.verify_members(stage, manifest, "receipt-bytes:" + self.package_name)

    def test_member_signature_precedence(self):
        stage, manifest = self.member_stage()
        release = self.root / "Release"
        release.write_bytes(release.read_bytes() + b"Label: Tampered\n")
        self.expected["release"] = sha(release.read_bytes())
        self.verify_members(stage, manifest, "release-signature")

    def test_member_archive_controls(self):
        import io
        import runpy
        import tarfile
        module = runpy.run_path(str(BUILDER))
        inspect_tar, refused = module["inspect_tar"], module["Refused"]
        for names, kind, reason in (
                (("a/../b",), tarfile.REGTYPE, "unsafe-path"),
                (("/a",), tarfile.REGTYPE, "unsafe-path"),
                (("a", "./a"), tarfile.REGTYPE, "archive-duplicate-path"),
                (("a",), tarfile.FIFOTYPE, "archive-member-type"),
                (("a",), tarfile.LNKTYPE, "archive-member-type"),
                (("a",), tarfile.SYMTYPE, "unsafe-path")):
            with self.subTest(names=names, kind=kind):
                output = io.BytesIO()
                with tarfile.open(fileobj=output, mode="w", format=tarfile.USTAR_FORMAT) as archive:
                    for name in names:
                        member = tarfile.TarInfo(name)
                        member.type = kind
                        if kind == tarfile.SYMTYPE:
                            member.mode = 0o777
                            member.linkname = "../outside"
                        archive.addfile(member)
                with self.assertRaisesRegex(refused, reason):
                    inspect_tar(output.getvalue())

    def test_member_decompression_bound(self):
        import runpy
        module = runpy.run_path(str(BUILDER))
        with self.assertRaisesRegex(module["Refused"], "package-inspection-bound-or-format"):
            module["package_stream"](self.root / self.package_name, "--fsys-tarfile", 512)


    def elf_stage(self, variant=None, scripts=None, shell_mode=0o755, shell_target="dash", script_links=()):
        # Use the existing harmless host ELF fixture bytes; never execute them.
        stage, manifest = self.member_stage()
        for name, source, deps in (("bin/true", Path("/bin/true"), [LOADER, LIBC]),
                                   (LIBC, Path("/") / LIBC, [REAL_LOADER, LOADER]),
                                   (REAL_LOADER, Path("/") / REAL_LOADER, [])):
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, path)
            path.chmod(0o755)
            manifest["files"].append(dict(path=name, kind="file", mode=0o755, size=path.stat().st_size,
                                          sha256=sha(path.read_bytes()), package="swapz-fixture", requires=deps))
        (stage / LOADER).parent.mkdir(parents=True)
        target = "../" + REAL_LOADER
        (stage / LOADER).symlink_to(target)
        manifest["files"].append(dict(path=LOADER, kind="symlink", mode=0o777, size=len(target),
                                      sha256=sha(target.encode()), package="swapz-fixture", requires=[]))
        if variant == "ambiguous-library":
            name = "usr/lib/libc.so.6"
            path = stage / name
            path.parent.mkdir(parents=True)
            shutil.copyfile(stage / LIBC, path)
            path.chmod(0o755)
            manifest["files"].append(dict(path=name, kind="file", mode=0o755, size=path.stat().st_size,
                                          sha256=sha(path.read_bytes()), package="swapz-fixture",
                                          requires=[REAL_LOADER, LOADER]))
        elif variant == "non-elf-library":
            path = stage / LIBC
            path.write_bytes(b"not an ELF library")
            path.chmod(0o644)
            item = next(item for item in manifest["files"] if item["path"] == LIBC)
            item.update(mode=0o644, size=path.stat().st_size, sha256=sha(path.read_bytes()), requires=[])
        elif variant == "non-executable":
            (stage / "bin/true").chmod(0o644)
            next(item for item in manifest["files"] if item["path"] == "bin/true")["mode"] = 0o644
        if scripts is not None:
            shell = stage / "bin/dash"
            shutil.copyfile("/bin/dash", shell)
            shell.chmod(shell_mode)
            manifest["files"].append(dict(path="bin/dash", kind="file", mode=shell_mode,
                                          size=shell.stat().st_size, sha256=sha(shell.read_bytes()),
                                          package="swapz-fixture", requires=[LOADER, LIBC]))
            (stage / "bin/sh").symlink_to(shell_target)
            manifest["files"].append(dict(path="bin/sh", kind="symlink", mode=0o777,
                                          size=len(shell_target), sha256=sha(shell_target.encode()),
                                          package="swapz-fixture", requires=[]))
            for name, content, mode, deps in scripts:
                path = stage / name
                path.write_bytes(content)
                path.chmod(mode)
                manifest["files"].append(dict(path=name, kind="file", mode=mode, size=len(content),
                                              sha256=sha(content), package="swapz-fixture", requires=deps))
            for name, target in script_links:
                (stage / name).symlink_to(target)
                manifest["files"].append(dict(path=name, kind="symlink", mode=0o777,
                                              size=len(target), sha256=sha(target.encode()),
                                              package="swapz-fixture", requires=[]))
        package_root = self.root.parent / "elf-package"
        shutil.copytree(stage, package_root, symlinks=True)
        (package_root / "DEBIAN").mkdir()
        (package_root / "DEBIAN").chmod(0o755)
        (package_root / "DEBIAN/control").write_text("Package: swapz-fixture\nVersion: 1.0\nArchitecture: amd64\n"
                                                    "Maintainer: Fixture <fixture@example.invalid>\nDescription: Harmless ELF fixture\n")
        package_name = self.package_name.replace("_all.deb", "_amd64.deb")
        package = self.root / package_name
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(package_root), str(package)],
                       check=True, capture_output=True, timeout=20)
        data = package.read_bytes()
        self.manifest["packages"][0].update(architecture="amd64", filename=package_name)
        self.repin_manifest()
        self.replace_index((f"Package: swapz-fixture\nVersion: 1.0\nArchitecture: amd64\nFilename: {package_name}\n"
                            f"Size: {len(data)}\nSHA256: {sha(data)}\nDescription: Fixture\n\n").encode())
        return stage, manifest

    def test_elf_member_signed_chain(self):
        self.verify_members(*self.elf_stage(), elf_fixture=True)

    def test_elf_member_opt_in_required(self):
        self.verify_members(*self.elf_stage(), "stage-executable-closure-unqualified")

    def test_elf_member_missing_loader_edge(self):
        stage, manifest = self.elf_stage()
        next(item for item in manifest["files"] if item["path"] == "bin/true")["requires"].remove(LOADER)
        self.verify_members(stage, manifest, "stage-elf-loader", elf_fixture=True)

    def test_elf_member_missing_library_edge(self):
        stage, manifest = self.elf_stage()
        next(item for item in manifest["files"] if item["path"] == "bin/true")["requires"].remove(LIBC)
        self.verify_members(stage, manifest, "stage-elf-library:libc.so.6", elf_fixture=True)

    def test_elf_member_extra_edge(self):
        stage, manifest = self.elf_stage()
        next(item for item in manifest["files"] if item["path"] == "bin/true")["requires"].append("usr/share/swapz-fixture/data")
        self.verify_members(stage, manifest, "stage-elf-dependency-claim", elf_fixture=True)

    def test_elf_member_ambiguous_library(self):
        self.verify_members(*self.elf_stage("ambiguous-library"), "stage-elf-library:libc.so.6", elf_fixture=True)

    def test_elf_member_non_elf_library(self):
        self.verify_members(*self.elf_stage("non-elf-library"), "stage-elf-library-type:libc.so.6", elf_fixture=True)

    def test_elf_member_non_executable_mode(self):
        self.verify_members(*self.elf_stage("non-executable"), "stage-elf-executable-mode", elf_fixture=True)

    def test_elf_member_lifecycle_refusal(self):
        stage, manifest = self.elf_stage()
        manifest["kernel_release"] = "fixture-release"
        self.verify_members(stage, manifest, "stage-elf-fixture-only", elf_fixture=True)

    def test_elf_member_link_target_missing(self):
        stage, manifest = self.elf_stage()
        manifest["files"] = [item for item in manifest["files"] if item["path"] != REAL_LOADER]
        # Remove the explicit reference too, so the implicit symlink edge is checked.
        next(item for item in manifest["files"] if item["path"] == LIBC)["requires"].remove(REAL_LOADER)
        self.verify_members(stage, manifest, "missing-dependency", elf_fixture=True)


    def script_stage(self, interpreter="/bin/sh", requires=None, mode=0o755, content=None, **kwargs):
        if content is None:
            content = ("#!" + interpreter + "\nexit 0\n").encode()
        if requires is None:
            requires = ["bin/sh"]
        return self.elf_stage(scripts=[("bin/fixture-script", content, mode, requires)], **kwargs)

    def verify_script(self, stage, manifest, reason=None):
        self.verify_members(stage, manifest, reason, elf_fixture=True, script_fixture=True)

    def test_script_member_signed_direct(self):
        self.verify_script(*self.script_stage())

    def test_script_member_signed_chain(self):
        self.verify_script(*self.elf_stage(scripts=[
            ("bin/fixture-script", b"#!/bin/wrapper\nexit 0\n", 0o755, ["bin/wrapper"]),
            ("bin/wrapper", b"#!/bin/sh\nexit 0\n", 0o755, ["bin/sh"])]))

    def test_script_member_opt_in(self):
        self.verify_members(*self.script_stage(), "stage-executable-closure-unqualified", elf_fixture=True)

    def test_script_member_requires_elf(self):
        self.verify_members(*self.script_stage(), "stage-script-requires-elf", script_fixture=True)

    def test_script_member_env(self):
        self.verify_script(*self.script_stage("/usr/bin/env"), "stage-script-env")

    def test_script_member_arguments(self):
        self.verify_script(*self.script_stage("/bin/sh -e"), "stage-script-shebang")

    def test_script_member_relative(self):
        self.verify_script(*self.script_stage("bin/sh"), "stage-script-shebang")

    def test_script_member_traversal(self):
        self.verify_script(*self.script_stage("/bin/../bin/sh"), "unsafe-path")

    def test_script_member_header_bound(self):
        self.verify_script(*self.script_stage(content=b"#!/bin/" + b"x" * 128 + b"\n"), "stage-script-shebang")

    def test_script_member_missing_edge(self):
        self.verify_script(*self.script_stage(requires=[]), "stage-script-dependency-claim")

    def test_script_member_extra_edge(self):
        self.verify_script(*self.script_stage(requires=["bin/sh", "bin/true"]), "stage-script-dependency-claim")

    def test_script_member_missing_interpreter(self):
        self.verify_script(*self.script_stage("/bin/missing", ["bin/missing"]), "missing-dependency")

    def test_script_member_cycle(self):
        self.verify_script(*self.elf_stage(scripts=[
            ("bin/fixture-script", b"#!/bin/wrapper\nexit 0\n", 0o755, ["bin/wrapper"]),
            ("bin/wrapper", b"#!/bin/fixture-script\nexit 0\n", 0o755, ["bin/fixture-script"])]), "stage-script-cycle")

    def test_script_member_depth_bound(self):
        scripts = [(f"bin/chain-{index}", f"#!/bin/chain-{index+1}\nexit 0\n".encode(),
                    0o755, [f"bin/chain-{index+1}"]) for index in range(4)]
        scripts.append(("bin/chain-4", b"#!/bin/sh\nexit 0\n", 0o755, ["bin/sh"]))
        self.verify_script(*self.elf_stage(scripts=scripts), "stage-script-depth")

    def test_script_member_wrong_mode(self):
        self.verify_script(*self.script_stage(mode=0o644), "stage-script-executable-mode")

    def test_script_member_interpreter_mode(self):
        self.verify_script(*self.script_stage(shell_mode=0o644), "stage-elf-executable-mode")

    def test_script_member_interpreter_substitution(self):
        stage, manifest = self.script_stage()
        (stage / "bin/sh").unlink()
        (stage / "bin/sh").symlink_to("true")
        self.verify_script(stage, manifest, "stage-member-bytes")

    def test_script_member_wrong_terminal(self):
        self.verify_script(*self.script_stage(shell_target="true"), "stage-script-interpreter")

    def test_script_member_interpreter_elf_edge(self):
        stage, manifest = self.script_stage()
        next(item for item in manifest["files"] if item["path"] == "bin/dash")["requires"].remove(LIBC)
        self.verify_script(stage, manifest, "stage-elf-library:libc.so.6")

    def test_script_member_signature_first(self):
        stage, manifest = self.script_stage("/usr/bin/env")
        release = self.root / "Release"
        release.write_bytes(release.read_bytes() + b"Label: Tampered\n")
        self.expected["release"] = sha(release.read_bytes())
        self.verify_script(stage, manifest, "release-signature")

    def test_script_member_lifecycle_refusal(self):
        stage, manifest = self.script_stage()
        manifest["kernel_release"] = "fixture-release"
        self.verify_script(stage, manifest, "stage-elf-fixture-only")


    def test_script_member_maximum_chain(self):
        scripts = [(f"bin/chain-{index}", f"#!/bin/chain-{index+1}\nexit 0\n".encode(),
                    0o755, [f"bin/chain-{index+1}"]) for index in range(3)]
        scripts.append(("bin/chain-3", b"#!/bin/sh\nexit 0\n", 0o755, ["bin/sh"]))
        self.verify_script(*self.elf_stage(scripts=scripts))

    def test_script_member_shared_alias(self):
        scripts = [(name, b"#!/bin/sh\nexit 0\n", 0o755, ["bin/sh"])
                   for name in ("bin/fixture-script", "bin/second-script")]
        self.verify_script(*self.elf_stage(scripts=scripts, shell_target="shell-alias",
                                           script_links=[("bin/shell-alias", "dash")]))

    def test_script_member_alias_env(self):
        self.verify_script(*self.script_stage(shell_target="env", script_links=[("bin/env", "dash")]),
                           "stage-script-env")

    def test_script_member_alias_extra_edge(self):
        stage, manifest = self.script_stage(shell_target="shell-alias",
                                            script_links=[("bin/shell-alias", "dash")])
        next(item for item in manifest["files"] if item["path"] == "bin/shell-alias")["requires"] = ["bin/true"]
        self.verify_script(stage, manifest, "stage-script-link-dependency")

    def test_script_member_empty_fixture(self):
        self.verify_script(*self.elf_stage(), "stage-script-fixture-empty")

    def test_script_member_header_boundary(self):
        import runpy
        module = runpy.run_path(str(BUILDER))
        # The parser bound is independent of the narrower supported tar names.
        path = "bin/" + "x" * 120
        header = ("#!/" + path).encode()
        self.assertEqual(len(header), 127)
        self.assertEqual(module["script_interpreter"](header + b"\n"), path)
        for rejected in (header + b"x\n", b"#!/bin/sh"):
            with self.subTest(header_length=len(rejected)):
                with self.assertRaisesRegex(module["Refused"], "stage-script-shebang"):
                    module["script_interpreter"](rejected)

    def test_script_member_alias_bound(self):
        import runpy
        module = runpy.run_path(str(BUILDER))
        verify_link = module["verify_script_interpreter_link"]
        entries = {f"bin/link-{index}": ("fixture", f"link-{index+1}", []) for index in range(32)}
        entries["bin/link-32"] = ("fixture", None, [])
        resolved = {"bin/link-0": "bin/link-32"}
        self.assertEqual(verify_link(entries, resolved, "bin/link-0"), "bin/link-32")
        with self.assertRaisesRegex(module["Refused"], "stage-script-interpreter"):
            verify_link(entries, {"bin/link-0": "bin/other"}, "bin/link-0")
        entries["bin/link-32"] = ("fixture", "link-33", [])
        entries["bin/link-33"] = ("fixture", None, [])
        with self.assertRaisesRegex(module["Refused"], "symlink-cycle"):
            verify_link(entries, {"bin/link-0": "bin/link-33"}, "bin/link-0")
        entries["bin/link-1"] = ("fixture", "link-0", [])
        with self.assertRaisesRegex(module["Refused"], "symlink-cycle"):
            verify_link(entries, resolved, "bin/link-0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
