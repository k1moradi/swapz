#!/usr/bin/env python3
"""Offline, x86-64 newc writer. Never execute staged bytes or admit runtime."""
import argparse
import gzip
import hashlib
import json
import os
import posixpath
import re
import stat
import struct
import sys
import tempfile
from pathlib import Path

COMMANDS = "cc dmsetup modprobe mountpoint mount blockdev sfdisk udevadm blkid mkswap sha256sum python3 timeout stat findmnt awk sed grep install od tr cut basename readlink rm rmdir ls sleep cat chmod dd".split()
HELPERS = {
    "tests/tools/qualify-primary-lifecycle-nullblk.sh": "b2e5053a2c14294579f88ec4b04c1274d7bfaabb",
    "tests/tools/nullblk-identity.sh": "822a5a281bcd3ae0560c561559f5e35992214ffc",
    "tests/tools/owned-ram-resources.py": "977bde3db50c0e29b0988715adeb712cdcf24f01",
    "tests/runtime/native/zswap-origin-loaded-evidence-contract.py": "cf06b885bbca3107d84ffca81cb6e3e8542cb95d",
    "tests/runtime/native/zswap-origin-owned-ram-qualification.py": "5e0111062a6f0c04ac519216f62edcd16e9b8cc6",
}
EXTRAS = ("tests/tools/swap-inventory.sh", "tests/tools/primary-lifecycle-fault-shim.c",
          "src/userspace/swapzctl.c", "src/userspace/swapz-primary.c", "src/kernel/VERSION",
          "build/source-build-info.h", "build/kernel/experimental/dm-swapz.ko",
          "build/tests/device-roundtrip")
SEARCH = ("bin", "usr/bin", "sbin", "usr/sbin")
LIBS = ("lib", "lib64", "usr/lib", "usr/lib64", "lib/x86_64-linux-gnu", "usr/lib/x86_64-linux-gnu")
MAX_FILE = 64 * 1024 * 1024
MAX_TOTAL = 256 * 1024 * 1024
MAX_MANIFEST = 8 * 1024 * 1024
MAX_ENTRIES = 20000
INIT = b"#!/bin/sh\n# Offline preparation only; no authenticated owner/loaded identity.\nexit 77\n"


class Refused(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate-json-key")
        result[key] = value
    return result


def digest(data):
    return hashlib.sha256(data).hexdigest()


def path_name(name):
    require(isinstance(name, str) and len(name) <= 512 and
            all(re.fullmatch(r"[A-Za-z0-9_+.@=-]+", part) and part not in (".", "..")
                for part in name.split("/")) and name not in ("init", "TRAILER!!!"), "unsafe-path")
    return name


def confined_target(name, target):
    require(isinstance(target, str) and 0 < len(target) <= 512 and not target.startswith("/"), "unsafe-symlink")
    parts = target.split("/")
    require(all(part == ".." or re.fullmatch(r"[A-Za-z0-9_+.@=-]+", part) and part != "." for part in parts) and
            target == posixpath.normpath(target), "unsafe-symlink")
    result = posixpath.normpath(posixpath.join(posixpath.dirname(name), target))
    return path_name(result)


def read_staged(root, name, limit, link=False, expected_mode=None):
    # Descriptor-relative traversal never follows a parent or leaf symlink.
    directory = os.dup(root)
    try:
        parts = name.split("/")
        for part in parts[:-1]:
            next_directory = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = next_directory
        before = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
        identity = lambda s: (s.st_dev, s.st_ino, s.st_mode, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_nlink)
        if expected_mode is not None:
            require(stat.S_IMODE(before.st_mode) == expected_mode and before.st_nlink == 1, "stage-mode-or-hardlink")
        if link:
            require(stat.S_ISLNK(before.st_mode), "not-symlink")
            data = os.readlink(parts[-1], dir_fd=directory).encode("utf-8")
            if expected_mode is not None:
                after = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
                require(len(data) <= limit and identity(before) == identity(after), "input-changed")
            return data
        require(stat.S_ISREG(before.st_mode) and before.st_size <= limit, "not-regular-or-oversize")
        fd = os.open(parts[-1], os.O_PATH | os.O_NOFOLLOW, dir_fd=directory)
        try:
            require(stat.S_ISREG(os.fstat(fd).st_mode), "not-regular")
            readable = os.open(f"/proc/self/fd/{fd}", os.O_RDONLY | os.O_NONBLOCK)
        finally:
            os.close(fd)
        with os.fdopen(readable, "rb") as stream:
            opened = os.fstat(stream.fileno())
            require(stat.S_ISREG(opened.st_mode) and opened.st_size <= limit, "not-regular-or-oversize")
            data = stream.read(limit + 1)
            after = os.fstat(stream.fileno())
            require(len(data) == opened.st_size <= limit and identity(before) == identity(opened) == identity(after), "input-changed")
            return data
    finally:
        os.close(directory)


def elf_dependencies(data):
    """Read program headers and dynamic strings, never load or run an ELF."""
    require(len(data) >= 64 and data[:7] == b"\x7fELF\x02\x01\x01", "unsupported-elf")
    fields = struct.unpack_from("<HHIQQQIHHHHHH", data, 16)
    kind, machine, _, _, offset, _, _, _, entry_size, count, *_ = fields
    require(machine == 62 and kind in (2, 3) and entry_size == 56 and 0 < count <= 1024 and offset + count * 56 <= len(data), "elf-header")
    loads, dynamic, interpreter = [], None, None
    for index in range(count):
        tag, _, start, address, _, size, _, _ = struct.unpack_from("<IIQQQQQQ", data, offset + index * 56)
        require(start + size <= len(data), "elf-segment-bound")
        if tag == 1:
            loads.append((address, start, size))
        elif tag == 2:
            require(dynamic is None and size % 16 == 0 and size <= 1024 * 1024, "elf-dynamic-bound")
            dynamic = (start, size)
        elif tag == 3:
            require(interpreter is None and 1 < size <= 512 and data[start + size - 1] == 0, "elf-interpreter")
            interpreter = data[start:start + size - 1].decode("ascii")
            require(interpreter.startswith("/"), "elf-interpreter")
    needed = []
    if dynamic:
        tags = {}
        start, size = dynamic
        terminated = False
        for index in range(start, start + size, 16):
            tag, value = struct.unpack_from("<qQ", data, index)
            if tag == 0:
                terminated = True
                break
            require(tag not in (15, 29, 0x6ffffefb, 0x6ffffefc, 0x7fffffff, 0x7ffffffd), "unsupported-elf-search-or-filter")
            tags.setdefault(tag, []).append(value)
        require(terminated, "elf-dynamic-termination")
        if 1 in tags:
            require(len(tags.get(5, [])) == len(tags.get(10, [])) == 1, "elf-string-table")
            address, size = tags[5][0], tags[10][0]
            candidates = [start + address - base for base, start, length in loads if base <= address and address + size <= base + length]
            require(len(candidates) == 1 and size <= MAX_FILE, "elf-string-bound")
            strings = data[candidates[0]:candidates[0] + size]
            for index in tags[1]:
                end = strings.find(b"\0", index, min(index + 513, len(strings)))
                require(0 <= index < end, "elf-needed-string")
                name = strings[index:end].decode("ascii")
                require(re.fullmatch(r"[A-Za-z0-9_.+-]+", name), "elf-needed-name")
                needed.append(name)
    return interpreter, needed


def build(root, manifest_bytes, expected_hash, profile, output):
    require(len(manifest_bytes) <= MAX_MANIFEST and digest(manifest_bytes) == expected_hash, "manifest-hash")
    manifest = json.loads(manifest_bytes, object_pairs_hook=unique)
    require(set(manifest) == {"files", "packages", "kernel_release"}, "manifest-fields")
    files, packages = manifest["files"], manifest["packages"]
    require(isinstance(files, list) and 0 < len(files) <= MAX_ENTRIES and isinstance(packages, dict), "manifest-bound")
    entries = {}
    total = 0
    for item in files:
        require(set(item) == {"path", "kind", "mode", "size", "sha256", "package", "requires"}, "entry-fields")
        name = path_name(item["path"])
        require(name not in entries, "duplicate-path")
        require(item["kind"] in ("file", "symlink") and item["mode"] in (0o644, 0o755, 0o777) and
                (item["mode"] == 0o777) == (item["kind"] == "symlink"), "entry-kind-mode")
        size = item["size"]
        require(type(size) is int and 0 <= size <= MAX_FILE and total + size <= MAX_TOTAL, "size-bound")
        total += size
        require(isinstance(item["requires"], list) and len(item["requires"]) <= MAX_ENTRIES and item["package"] in packages, "entry-dependencies")
        entries[name] = item
    for name in entries:
        require(not any(parent in entries for parent in parents(name)), "non-directory-parent")
    def resolve(name):
        seen = set()
        while name in payload and entries[name]["kind"] == "symlink":
            require(name not in seen and len(seen) < 32, "symlink-cycle")
            seen.add(name)
            name = confined_target(name, payload[name].decode("utf-8"))
        require(name in payload, "missing-dependency")
        return name
    def command(name):
        matches = [f"{folder}/{name}" for folder in SEARCH if f"{folder}/{name}" in entries]
        require(matches, "missing-command:" + name)
        resolved = {resolve(path) for path in matches}
        require(len(resolved) == 1 and entries[next(iter(resolved))]["mode"] == 0o755, "ambiguous-or-nonexecutable-command")
    if profile == "lifecycle":
        missing = [name for name in COMMANDS + ["bash", "sh", "dirname", "as", "ld"] if not any(f"{folder}/{name}" in entries for folder in SEARCH)]
        require(not missing, "missing-commands:" + ",".join(missing))
    payload = {}
    for name, item in entries.items():
        data = read_staged(root, name, item["size"], item["kind"] == "symlink")
        require(len(data) == item["size"] and digest(data) == item["sha256"], "input-hash:" + name)
        payload[name] = data
    for package, info in packages.items():
        require(set(info) == {"version", "license", "requires"} and isinstance(info["version"], str) and
                0 < len(info["version"]) <= 256 and isinstance(info["requires"], list) and
                all(dep in packages for dep in info["requires"]), "package-metadata")
        license_path = resolve(path_name(info["license"]))
        require(payload[license_path] and entries[license_path]["package"] == package, "package-license")
    require(entries[resolve("bin/sh")]["mode"] == 0o755, "missing-init-interpreter")
    for name, item in entries.items():
        if item["kind"] == "symlink":
            resolve(name)
            continue
        declared = {path_name(dep) for dep in item["requires"]}
        require(len(declared) == len(item["requires"]), "duplicate-dependency")
        for dep in declared:
            resolve(dep)
        data = payload[name]
        if data.startswith(b"\x7fELF") and not name.endswith(".ko"):
            interpreter, needed = elf_dependencies(data)
            if interpreter:
                path = path_name(interpreter[1:])
                require(path in declared and payload[resolve(path)].startswith(b"\x7fELF"), "missing-loader")
            for library in needed:
                matches = [f"{folder}/{library}" for folder in LIBS if f"{folder}/{library}" in entries]
                require(matches and len({resolve(path) for path in matches}) == 1 and
                        any(path in declared for path in matches) and payload[resolve(matches[0])].startswith(b"\x7fELF"), "missing-or-ambiguous-library:" + library)
        elif item["mode"] == 0o755:
            require(data.startswith(b"#!"), "unsupported-executable")
            line = data.split(b"\n", 1)[0][2:].decode("ascii").split()
            require(1 <= len(line) <= 2 and line[0].startswith("/"), "unsupported-shebang")
            interpreter = path_name(line[0][1:])
            require(interpreter in declared and entries[resolve(interpreter)]["mode"] == 0o755, "missing-script-interpreter")
            if interpreter == "usr/bin/env":
                require(len(line) == 2 and any(f"{folder}/{line[1]}" in declared for folder in SEARCH), "missing-env-interpreter")
                command(line[1])
    if profile == "lifecycle":
        for name in COMMANDS + ["bash", "sh", "dirname", "as", "ld"]:
            command(name)
        for name, expected in HELPERS.items():
            data = payload[resolve(name)]
            require(hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest() == expected, "helper-pin:" + name)
        for name in EXTRAS:
            resolve(name)
        release = manifest["kernel_release"]
        require(isinstance(release, str) and re.fullmatch(r"[A-Za-z0-9_.+-]+", release), "kernel-release")
        for metadata in ("modules.dep", "modules.alias", "modules.builtin", "modules.dep.bin", "modules.alias.bin"):
            resolve(f"lib/modules/{release}/{metadata}")
        # Complete distro compiler/Python/udev inventories and module metadata need
        # independently verified upstream package receipts; this lane does not have them.
        raise Refused("full-inventory-not-qualified")
    require(profile == "fixture", "profile")
    dirs = {parent for name in entries for parent in parents(name)}
    require(len(entries) + len(dirs) <= MAX_ENTRIES, "archive-entry-bound")
    require(total + (len(entries) + len(dirs) + 2) * 640 <= MAX_TOTAL, "archive-size-bound")
    # No staged entrypoint can replace the unconditional AUTH0 refusal.
    with tempfile.NamedTemporaryFile(dir=output.parent, prefix=".initramfs-", delete=False) as temporary:
        temporary_name = temporary.name
        try:
            with gzip.GzipFile(filename="", mode="wb", fileobj=temporary, mtime=0, compresslevel=6) as archive:
                inode = 1
                for name in sorted(dirs | set(entries) | {"init"}):
                    if name in dirs:
                        mode, data = stat.S_IFDIR | 0o755, b""
                    elif name == "init":
                        mode, data = stat.S_IFREG | 0o755, INIT
                    else:
                        item = entries[name]
                        mode = (stat.S_IFLNK if item["kind"] == "symlink" else stat.S_IFREG) | item["mode"]
                        data = payload[name]
                    record(archive, inode, name, mode, data)
                    inode += 1
                record(archive, inode, "TRAILER!!!", 0, b"")
            temporary.flush()
            os.fsync(temporary.fileno())
            os.link(temporary_name, output)  # Atomic no-overwrite publication.
        finally:
            os.unlink(temporary_name)


def parents(name):
    parts = name.split("/")
    return ["/".join(parts[:index]) for index in range(1, len(parts))]


def record(archive, inode, name, mode, data):
    name = name.encode("ascii") + b"\0"
    fields = (inode, mode, 0, 0, 2 if stat.S_ISDIR(mode) else 1, 0, len(data), 0, 0, 0, 0, len(name), 0)
    header = b"070701" + b"".join(f"{field:08x}".encode() for field in fields)
    archive.write(header + name + b"\0" * (-(len(header) + len(name)) % 4))
    archive.write(data)
    archive.write(b"\0" * (-len(data) % 4))


# Receipt verification is a separate offline preflight, never lifecycle admission.
MAX_INDEX = 128 * 1024 * 1024
MAX_RECEIPT_PACKAGES = 512
MAX_RECEIPT_BYTES = 512 * 1024 * 1024


def receipt_path(name):
    require(isinstance(name, str) and 0 < len(name) <= 512 and
            all(re.fullmatch(r"[A-Za-z0-9_.+~%:@=-]+", part) and part not in (".", "..")
                for part in name.split("/")), "receipt-path")
    return name


def control_stanzas(data):
    """Bounded Debian control parser; duplicate fields are never last-wins."""
    import io
    fields, field, size = {}, None, 0
    for raw in io.BytesIO(data):
        line = raw.removesuffix(b"\n")
        require(len(line) <= 65536 and b"\0" not in line and b"\r" not in line,
                "control-line")
        if not line:
            if fields:
                yield {key: b"\n".join(value) for key, value in fields.items()}
            fields, field, size = {}, None, 0
            continue
        size += len(raw)
        require(size <= 1024 * 1024, "control-stanza-bound")
        if line.startswith((b" ", b"\t")):
            require(field is not None, "control-continuation")
            fields[field].append(line[1:])
        else:
            key, separator, value = line.partition(b":")
            field = key.lower()
            require(separator and re.fullmatch(rb"[a-z0-9][a-z0-9-]*", field) and
                    field not in fields, "control-field")
            fields[field] = [value.lstrip(b" \t")]
    if fields:
        yield {key: b"\n".join(value) for key, value in fields.items()}


def signed_size(value, limit):
    require(re.fullmatch(rb"[0-9]{1,10}", value), "receipt-size")
    size = int(value)
    require(0 < size <= limit, "receipt-size")
    return size


def signed_hash(value):
    require(re.fullmatch(rb"[0-9a-f]{64}", value), "receipt-digest")
    return value.decode("ascii")


def checked_receipt_read(root, name, size, expected):
    data = read_staged(root, receipt_path(name), size)
    require(len(data) == size and digest(data) == expected, "receipt-bytes:" + name)
    return data


def verify_signature(release, signature, keyring):
    import subprocess
    # Copy only previously read bytes to an isolated home. No default keyring,
    # network retrieval, package code, or untrusted executable is invoked.
    with tempfile.TemporaryDirectory(prefix="swapz-receipts-") as directory:
        home = Path(directory)
        for name, data in (("Release", release), ("Release.gpg", signature), ("archive.gpg", keyring)):
            (home / name).write_bytes(data)
        result = subprocess.run(["/usr/bin/gpgv", "--homedir", directory, "--keyring",
                                 str(home / "archive.gpg"), str(home / "Release.gpg"), str(home / "Release")],
                                cwd=directory, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=15, check=False)
        require(result.returncode == 0, "release-signature")


def verify_receipts(root, receipt_hash, release_hash, keyring_hash, member_check=None):
    """Verify the exact signed snapshot and selected .deb bytes, not their payload inventory."""
    import lzma
    raw = read_staged(root, "receipt.json", MAX_MANIFEST)
    require(digest(raw) == receipt_hash, "receipt-manifest-hash")
    receipt = json.loads(raw, object_pairs_hook=unique)
    require(set(receipt) == {"schema", "codename", "indexes", "packages"} and
            receipt["schema"] == "swapz-debian-receipts-v1" and
            isinstance(receipt["codename"], str) and re.fullmatch(r"[a-z0-9-]{1,64}", receipt["codename"]),
            "receipt-schema")
    indexes, packages = receipt["indexes"], receipt["packages"]
    require(isinstance(indexes, list) and 0 < len(indexes) <= 8 and
            isinstance(packages, list) and 0 < len(packages) <= MAX_RECEIPT_PACKAGES, "receipt-count")
    for name in indexes:
        require(re.fullmatch(r"[a-z0-9-]+/binary-amd64/Packages(?:\.xz)?", receipt_path(name)), "receipt-index-path")
    require(len(set(indexes)) == len(indexes), "receipt-duplicate-index")
    selected, names, filenames = {}, set(), set()
    for item in packages:
        require(set(item) == {"name", "version", "architecture", "filename"}, "receipt-package-fields")
        name, version, architecture, filename = (item[key] for key in ("name", "version", "architecture", "filename"))
        require(isinstance(name, str) and re.fullmatch(r"[a-z0-9][a-z0-9+.-]{1,127}", name) and
                isinstance(version, str) and re.fullmatch(r"[0-9][A-Za-z0-9.+:~\-]{0,255}", version) and
                architecture in ("amd64", "all") and receipt_path(filename).startswith("pool/") and
                filename.endswith(".deb"), "receipt-package-identity")
        require(name not in names and filename not in filenames, "receipt-duplicate-package")
        names.add(name)
        filenames.add(filename)
        selected[(name.encode(), version.encode(), architecture.encode())] = filename
    release = read_staged(root, "Release", MAX_MANIFEST)
    keyring = read_staged(root, "archive.gpg", MAX_MANIFEST)
    require(digest(release) == release_hash, "release-hash")
    require(digest(keyring) == keyring_hash, "keyring-hash")
    verify_signature(release, read_staged(root, "Release.gpg", MAX_MANIFEST), keyring)
    stanzas = list(control_stanzas(release))
    require(len(stanzas) == 1, "release-stanza")
    fields = stanzas[0]
    require(fields.get(b"codename") == receipt["codename"].encode() and
            b"amd64" in fields.get(b"architectures", b"").split(), "release-identity")
    hashes = {}
    for line in fields[b"sha256"].splitlines():
        if not line:
            continue
        parts = line.split()
        require(len(parts) == 3, "release-sha256-row")
        expected, size, name = parts
        name = receipt_path(name.decode("ascii"))
        require(name not in hashes, "release-duplicate-path")
        # Only selected index sizes are bounded here; other signed rows can be larger.
        hashes[name] = (size, signed_hash(expected))
    found, total = {}, 0
    for name in indexes:
        require(name in hashes, "release-missing-index")
        size, expected = hashes[name]
        raw = checked_receipt_read(root, name, signed_size(size, MAX_FILE), expected)
        if name.endswith(".xz"):
            decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=MAX_INDEX)
            raw = decoder.decompress(raw, max_length=MAX_INDEX + 1)
            require(len(raw) <= MAX_INDEX and decoder.eof and not decoder.unused_data, "index-xz-bound-or-trailing")
        for fields in control_stanzas(raw):
            identity = (fields[b"package"], fields[b"version"], fields[b"architecture"])
            if identity not in selected:
                continue
            require(identity not in found, "index-duplicate-package")
            filename = selected[identity]
            require(fields[b"filename"] == filename.encode(), "index-package-filename")
            size = signed_size(fields[b"size"], MAX_FILE)
            total += size
            require(total <= MAX_RECEIPT_BYTES, "receipt-total-bound")
            found[identity] = (size, signed_hash(fields[b"sha256"]),
                               tuple(fields.get(key) for key in (b"depends", b"pre-depends")))
    require(found.keys() == selected.keys(), "index-missing-package")
    for identity, filename in selected.items():
        size, expected, dependencies = found[identity]
        package = checked_receipt_read(root, filename, size, expected)
        require(package.startswith(b"!<arch>\n"), "receipt-not-deb")
        if member_check is not None:
            member_check(identity, package, dependencies)
    return len(found)


# Strict offline archive inspection: no archive path is ever extracted.
MAX_TAR_BYTES = MAX_TOTAL


def package_stream(package_path, option, limit):
    import resource
    import signal
    import subprocess

    def bound_child():
        resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024,) * 2)

    # Private regular output bounds decompression even before parsing headers.
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen(["/usr/bin/dpkg-deb", option, str(package_path)],
                              stdin=subprocess.DEVNULL, stdout=output,
                              stderr=subprocess.DEVNULL, start_new_session=True,
                              env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                              preexec_fn=bound_child) as process:
            try:
                status = process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                raise Refused("package-inspection-timeout") from None
        require(status == 0 and output.tell() < limit, "package-inspection-bound-or-format")
        output.seek(0)
        return output.read(limit)


def inspect_tar(raw):
    import tarfile
    entries, directories = {}, set()
    offset, count = 0, 0
    while offset + 512 <= len(raw):
        header = raw[offset:offset + 512]
        offset += 512
        if not any(header):
            require(len(raw) - offset >= 512 and not any(memoryview(raw)[offset:]) and
                    len(raw) % 512 == 0, "archive-trailer")
            break
        count += 1
        require(count <= MAX_ENTRIES, "archive-entry-bound")
        # Reject extension records before TarInfo can interpret them. Hard links,
        # sparse files and device nodes are intentionally unsupported.
        require(header[156:157] in (b"0", b"\0", b"5", b"2"), "archive-member-type")
        require(header[257:265] in (b"ustar\x0000", b"ustar  \x00"), "archive-header-format")
        for field in (header[:100], header[157:257]):
            require(not any(field.partition(b"\0")[2]), "archive-header-ambiguity")
        try:
            member = tarfile.TarInfo.frombuf(header, "ascii", "strict")
        except (tarfile.TarError, UnicodeError, ValueError):
            raise Refused("archive-header") from None
        # Read the original name, not TarInfo's directory-slash normalization.
        # The supported fixture format has no USTAR prefix or GNU extensions.
        if header[257:265] == b"ustar\x0000":
            require(not any(header[345:500]), "archive-header-prefix")
        try:
            name = header[:100].split(b"\0", 1)[0].decode("ascii")
        except UnicodeError:
            raise Refused("archive-header") from None
        require(member.mode & ~0o777 == 0, "archive-member-mode")
        if name in (".", "./"):
            require(member.isdir() and member.size == 0 and not member.linkname and "" not in directories,
                    "archive-root")
            directories.add("")
            continue
        if name.startswith("./"):
            name = name[2:]
        if member.isdir() and name.endswith("/"):
            name = name[:-1]
        name = path_name(name)
        require(member.name.rstrip("/") in (name, "./" + name), "archive-header-ambiguity")
        require(name not in entries and name not in directories, "archive-duplicate-path")
        require(0 <= member.size <= MAX_FILE, "archive-member-size")
        end = offset + member.size
        padded_end = (end + 511) & ~511
        require(padded_end <= len(raw) and not any(raw[end:padded_end]), "archive-member-bound")
        if member.isdir():
            require(member.size == 0 and not member.linkname, "archive-directory")
            directories.add(name)
        elif member.issym():
            require(member.size == 0 and member.mode == 0o777, "archive-symlink")
            confined_target(name, member.linkname)
            data = member.linkname.encode("ascii")
            entries[name] = ("symlink", member.mode, len(data), digest(data), member.linkname)
        else:
            require(member.isfile() and not member.linkname, "archive-member-type")
            entries[name] = ("file", member.mode, member.size, digest(memoryview(raw)[offset:end]), None)
        offset = padded_end
    else:
        raise Refused("archive-trailer")
    for name in entries.keys() | directories:
        require(not any(parent in entries for parent in parents(name)), "archive-nondirectory-parent")
    return entries, directories, count


# A deliberately small fixture profile, not general Linux exec or shell semantics.
MAX_SCRIPT_HEADER = 128
MAX_SCRIPT_DEPTH = 4
SCRIPT_FIXTURE_TERMINALS = ("bin/dash", "usr/bin/dash")


def script_interpreter(data):
    # Require a complete short LF-terminated absolute direct shebang. No optional
    # arguments, whitespace, env dispatch, relative paths or search expansion.
    newline = data.find(b"\n", 2, MAX_SCRIPT_HEADER)
    require(newline > 3 and data[2:3] == b"/", "stage-script-shebang")
    header = data[3:newline]
    require(re.fullmatch(rb"[A-Za-z0-9_+.@=/\-]+", header), "stage-script-shebang")
    path = path_name(header.decode("ascii"))
    require(posixpath.basename(path) != "env", "stage-script-env")
    return path


def verify_script_interpreter_link(entries, resolved, original):
    """Recheck a signed interpreter alias with the same bound as member resolution."""
    name = original
    seen = set()
    while True:
        require(name in entries, "stage-script-interpreter")
        _, target, dependencies = entries[name]
        if target is None:
            require(posixpath.basename(name) != "env", "stage-script-env")
            require(resolved.get(original) == name, "stage-script-interpreter")
            return name
        # Symlinks are verified independently; they cannot claim extra edges.
        require(not dependencies, "stage-script-link-dependency")
        require(posixpath.basename(name) != "env", "stage-script-env")
        require(name not in seen and len(seen) < 32, "symlink-cycle")
        seen.add(name)
        name = confined_target(name, target)


def verify_script_edges(entries, resolved, elf_members, script_members):
    require(script_members, "stage-script-fixture-empty")
    # Every hop is a verified member. The bounded chain walk cannot recurse on
    # attacker-controlled manifest depth, and ELF edges have already been checked.
    for name, interpreter in script_members.items():
        require(set(entries[name][2]) == {interpreter}, "stage-script-dependency-claim")
        require(interpreter in resolved, "stage-script-interpreter")
    # Cache only successful interpreter walks. A shared alias is checked once,
    # even when many scripts or overlapping script chains reference it.
    checked_interpreters = {}
    for original in script_members:
        seen = set()
        name = original
        while name in script_members:
            require(name not in seen, "stage-script-cycle")
            require(len(seen) < MAX_SCRIPT_DEPTH, "stage-script-depth")
            seen.add(name)
            interpreter = script_members[name]
            if interpreter not in checked_interpreters:
                checked_interpreters[interpreter] = verify_script_interpreter_link(entries, resolved, interpreter)
            name = checked_interpreters[interpreter]
        terminal = elf_members.get(name)
        # Only the direct signed dash fixture is admitted. ELF metadata cannot
        # establish arbitrary interpreter semantics or dynamic dispatch behavior.
        require(name in SCRIPT_FIXTURE_TERMINALS and terminal is not None and
                terminal[1] == 0o755 and (terminal[0] == 2 or terminal[2] is not None),
                "stage-script-interpreter")


class MemberProof:
    """Collect metadata only from the exact bytes verified by signed receipts."""
    def __init__(self, elf_fixture=False, script_fixture=False):
        require(not script_fixture or elf_fixture, "stage-script-requires-elf")
        self.elf_fixture = elf_fixture
        self.script_fixture = script_fixture
        self.packages = {}
        self.entries = {}
        self.directories = set()
        self.total = 0
        self.count = 0

    def add(self, identity, package, signed_dependencies):
        name, version, architecture = (value.decode("ascii") for value in identity)
        # Dependency alternatives, version expressions and virtual providers are
        # not qualified here. Refuse rather than accepting a claimed empty graph.
        require(not any(signed_dependencies), "package-dependencies-unqualified")
        with tempfile.TemporaryDirectory(prefix="swapz-member-proof-") as directory:
            archive = Path(directory) / "verified.deb"
            archive.write_bytes(package)
            fields = list(control_stanzas(package_stream(archive, "--field", MAX_MANIFEST)))
            require(len(fields) == 1 and tuple(fields[0].get(key) for key in
                    (b"package", b"version", b"architecture")) == identity, "archive-package-identity")
            require(not any(fields[0].get(key) for key in (b"depends", b"pre-depends")),
                    "package-dependencies-unqualified")
            remaining = MAX_TAR_BYTES - self.total
            require(remaining > 0, "archive-total-bound")
            raw = package_stream(archive, "--fsys-tarfile", remaining)
        self.total += len(raw)
        entries, directories, count = inspect_tar(raw)
        self.count += count
        require(self.count <= MAX_ENTRIES, "archive-entry-bound")
        require(not (entries.keys() & (self.entries.keys() | self.directories)) and
                not (directories & self.entries.keys()), "archive-ambiguous-owner")
        self.entries.update((path, (name, member)) for path, member in entries.items())
        self.directories.update(directories)
        self.packages[name] = version

    def verify(self, root, raw, expected_hash):
        for name in self.entries.keys() | self.directories:
            require(not any(parent in self.entries for parent in parents(name)), "archive-nondirectory-parent")
        require(len(raw) <= MAX_MANIFEST and digest(raw) == expected_hash, "stage-manifest-hash")
        manifest = json.loads(raw, object_pairs_hook=unique)
        require(set(manifest) == {"files", "packages", "kernel_release"}, "stage-manifest-fields")
        files, packages = manifest["files"], manifest["packages"]
        require(not self.elf_fixture or manifest["kernel_release"] is None, "stage-elf-fixture-only")
        require(isinstance(files, list) and 0 < len(files) <= MAX_ENTRIES and
                isinstance(packages, dict) and packages.keys() == self.packages.keys(), "stage-package-set")
        entries, elf_members, script_members = {}, {}, {}
        total = 0
        for item in files:
            require(set(item) == {"path", "kind", "mode", "size", "sha256", "package", "requires"}, "entry-fields")
            name = path_name(item["path"])
            require(name not in entries, "duplicate-path")
            require(name in self.entries, "stage-member-missing")
            owner, member = self.entries[name]
            kind, mode, size, expected, target = member
            require(type(item["size"]) is int and type(item["mode"]) is int and
                    (item["package"], item["kind"], item["mode"], item["size"], item["sha256"]) ==
                    (owner, kind, mode, size, expected), "stage-member-mismatch")
            require(mode in ((0o777,) if kind == "symlink" else (0o644, 0o755)), "entry-kind-mode")
            total += size
            require(total <= MAX_TOTAL, "size-bound")
            data = read_staged(root, name, size, kind == "symlink", expected_mode=mode)
            require(len(data) == size and digest(data) == expected, "stage-member-bytes")
            # Default remains data-only. The opt-in fixture checks only static
            # ELF interpreter/DT_NEEDED edges, never execution or import closure.
            if kind == "file" and self.elf_fixture and data.startswith(b"\x7fELF"):
                interpreter, needed = elf_dependencies(data)
                elf_kind = struct.unpack_from("<H", data, 16)[0]
                require(not (elf_kind == 2 or interpreter) or mode == 0o755, "stage-elf-executable-mode")
                elf_members[name] = (elf_kind, mode, interpreter, needed)
            elif kind == "file" and self.script_fixture and data.startswith(b"#!"):
                require(mode == 0o755, "stage-script-executable-mode")
                script_members[name] = script_interpreter(data)
            else:
                require(kind == "symlink" or (mode == 0o644 and not data.startswith((b"\x7fELF", b"#!"))),
                        "stage-executable-closure-unqualified")
            deps = item["requires"]
            require(isinstance(deps, list) and len(deps) <= MAX_ENTRIES and
                    len({path_name(dep) for dep in deps}) == len(deps), "entry-dependencies")
            entries[name] = (owner, target, deps)
        for package, info in packages.items():
            require(set(info) == {"version", "license", "requires"} and
                    info["version"] == self.packages[package] and info["requires"] == [], "stage-package-metadata")
            license_path = path_name(info["license"])
            require(license_path in entries and entries[license_path][:2] == (package, None) and
                    self.entries[license_path][1][2] > 0, "package-license")
        resolved = {}
        for name, (owner, target, deps) in entries.items():
            require(all(dep in entries for dep in deps), "missing-dependency")
            original = name
            seen = set()
            while target is not None:
                require(name not in seen and len(seen) < 32, "symlink-cycle")
                seen.add(name)
                name = confined_target(name, target)
                require(name in entries, "missing-dependency")
                target = entries[name][1]
            resolved[original] = name
        if self.elf_fixture:
            require(elf_members, "stage-elf-fixture-empty")
            for name, (_, _, interpreter, needed) in elf_members.items():
                declared = set(entries[name][2])
                proven = set()
                if interpreter:
                    path = path_name(interpreter[1:])
                    loader = elf_members.get(resolved.get(path))
                    require(path in declared and loader is not None and loader[0] == 3 and loader[1] == 0o755 and
                            loader[2] is None, "stage-elf-loader")
                    proven.add(path)
                for library in needed:
                    matches = {f"{folder}/{library}" for folder in LIBS if f"{folder}/{library}" in entries}
                    targets = {resolved[path] for path in matches}
                    require(len(targets) == 1 and matches & declared, "stage-elf-library:" + library)
                    target = elf_members.get(next(iter(targets)))
                    require(target is not None and target[0] == 3, "stage-elf-library-type:" + library)
                    proven.update(matches & declared)
                require(proven == declared, "stage-elf-dependency-claim")
        if self.script_fixture:
            verify_script_edges(entries, resolved, elf_members, script_members)
        return len(entries)


def receipt_main(arguments):
    import lzma
    import subprocess
    parser = argparse.ArgumentParser(description="Offline signed Debian snapshot receipt and optional staged member verification")
    parser.add_argument("--root", type=Path, required=True)
    for name in ("receipt", "release", "keyring"):
        parser.add_argument("--" + name + "-sha256", required=True)
    parser.add_argument("--stage-root", type=Path)
    parser.add_argument("--stage-manifest", type=Path)
    parser.add_argument("--stage-manifest-sha256")
    parser.add_argument("--fixture-elf-members", action="store_true", help="Static ELF edges in an offline fixture only")
    parser.add_argument("--fixture-script-members", action="store_true",
                        help="Direct signed script interpreter edges in an offline fixture only")
    args = parser.parse_args(arguments)
    try:
        options = (args.stage_root, args.stage_manifest, args.stage_manifest_sha256)
        require(not any(options) or all(options), "stage-options-incomplete")
        require(not (args.fixture_elf_members or args.fixture_script_members) or all(options), "stage-options-incomplete")
        require(not args.fixture_script_members or args.fixture_elf_members, "stage-script-requires-elf")
        proof = MemberProof(elf_fixture=args.fixture_elf_members,
                            script_fixture=args.fixture_script_members) if all(options) else None
        root = os.open(args.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            count = verify_receipts(root, args.receipt_sha256, args.release_sha256, args.keyring_sha256,
                                    member_check=proof.add if proof is not None else None)
        finally:
            os.close(root)
        if proof is not None:
            directory = os.open(args.stage_manifest.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                raw = read_staged(directory, args.stage_manifest.name, MAX_MANIFEST)
            finally:
                os.close(directory)
            stage = os.open(args.stage_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                members = proof.verify(stage, raw, args.stage_manifest_sha256)
            finally:
                os.close(stage)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, struct.error, lzma.LZMAError, subprocess.TimeoutExpired) as error:
        reason = str(error) if isinstance(error, Refused) else type(error).__name__
        print("INITRAMFS_RECEIPTS_BLOCKED=" + reason, file=sys.stderr)
        return 2
    if proof is not None:
        fixture_marker = " ELF_STATIC_FIXTURE=1" if args.fixture_elf_members else ""
        if args.fixture_script_members:
            fixture_marker += " SCRIPT_STATIC_FIXTURE=1"
        print(f"INITRAMFS_MEMBERS_VERIFIED={members} RECEIPTS_VERIFIED={count}{fixture_marker} DEPENDENCY_CLOSURE_UNQUALIFIED=1 AUTH=0 RUNTIME=NO_GO")
    else:
        print(f"INITRAMFS_RECEIPTS_VERIFIED={count} PAYLOAD_UNQUALIFIED=1 AUTH=0 RUNTIME=NO_GO")
    return 0


def main():
    if sys.argv[1:2] == ["--verify-receipts"]:
        return receipt_main(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--profile", choices=("fixture", "lifecycle"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        manifest_directory = os.open(args.manifest.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            manifest = read_staged(manifest_directory, args.manifest.name, MAX_MANIFEST)
        finally:
            os.close(manifest_directory)
        root = os.open(args.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            build(root, manifest, args.manifest_sha256, args.profile, args.output)
        finally:
            os.close(root)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, struct.error) as error:
        reason = str(error) if isinstance(error, Refused) else type(error).__name__
        print("INITRAMFS_BLOCKED=" + reason, file=sys.stderr)
        return 2
    print("INITRAMFS_FIXTURE_PACKAGED=1 AUTH=0 RUNTIME=NO_GO")
    return 0


if __name__ == "__main__":
    sys.exit(main())
