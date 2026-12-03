"""Private same-boot/running-kernel binding for algorithm RAM receipts.

These identifiers establish continuity, not module signing or load evidence.
Never add either digest or its raw input to the public qualification report.
"""
import hashlib
import os
from pathlib import Path
import re
import struct

SCHEMA = "swapz-algorithm-ram-development-evidence-v2"
_BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
_KERNEL_NOTES = Path("/sys/kernel/notes")


def _read_bounded(path, limit):
    with path.open("rb") as source:
        data = source.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError("RAM identity source has invalid length")
    return data


def _boot_id():
    value = _read_bounded(_BOOT_ID, 37)
    if (re.fullmatch(rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\n", value) is None or
            value == b"00000000-0000-0000-0000-000000000000\n"):
        raise ValueError("RAM boot identity is malformed")
    return value[:-1]


def _kernel_build_id():
    # Linux exposes notes of the *running* kernel, not a disk image or module.
    notes = _read_bounded(_KERNEL_NOTES, 65536)
    offset = 0
    build_id = None
    while offset < len(notes):
        if len(notes) - offset < 12:
            raise ValueError("RAM kernel notes are malformed")
        name_size, value_size, note_type = struct.unpack_from("=III", notes, offset)
        offset += 12
        value_offset = offset + ((name_size + 3) & ~3)
        next_offset = value_offset + ((value_size + 3) & ~3)
        if next_offset > len(notes):
            raise ValueError("RAM kernel notes are malformed")
        if note_type == 3 and notes[offset:offset + name_size] == b"GNU\0":
            value = notes[value_offset:value_offset + value_size]
            if build_id is not None or not 4 <= len(value) <= 64 or not any(value):
                raise ValueError("RAM kernel build identity is malformed")
            build_id = value
        offset = next_offset
    if build_id is None:
        raise ValueError("RAM kernel build identity is unavailable")
    return build_id


def current_identity():
    """Return only domain-separated private digests; fail closed if unknown."""
    try:
        boot = _boot_id()
        kernel = os.uname()
        fields = (kernel.sysname, kernel.release, kernel.version, kernel.machine)
        if fields[0] != "Linux" or any(
                not isinstance(field, str) or not field or len(field) > 1024 or
                "\0" in field for field in fields):
            raise ValueError("RAM kernel identity is malformed")
        build_id = _kernel_build_id()
        if _boot_id() != boot or os.uname() != kernel:
            raise ValueError("RAM identity changed while sampling")
        return {
            "boot_sha256": hashlib.sha256(b"swapz RAM boot\0" + boot).hexdigest(),
            "kernel_sha256": hashlib.sha256(
                b"swapz RAM kernel\0" + b"\0".join(
                    field.encode("utf-8") for field in fields) + b"\0" +
                build_id).hexdigest(),
        }
    except (OSError, ValueError, UnicodeError) as error:
        # Do not expose host identifiers or raw OS exception text.
        raise ValueError("algorithm RAM boot/kernel identity unavailable") from error


def valid_identity(identity):
    return (isinstance(identity, dict) and
            set(identity) == {"boot_sha256", "kernel_sha256"} and
            all(isinstance(value, str) and
                re.fullmatch(r"[0-9a-f]{64}", value) is not None and
                value != "0" * 64 for value in identity.values()))
