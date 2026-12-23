#!/usr/bin/env python3
"""One expanded-config staged x86_64 boot-image/link qualification; never boot or execute kernel/module."""
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
import time

ROOT = Path(__file__).resolve().parents[2]
FREEZE = "ea486df6b04d12ba453e32a2ee68bc1842b9e164"
R121 = "e1a7c019128415bfab8371b5eddac5033c342b84"
TASK = "557bbf931365c5af29a55b87279b029754170ccb"
R120 = "43da53a6345eab9b3a15b129291bd9d2d20e0ede"
LINUX = "c339f4010dea8b0d754f84ace70cd1b089878ef8"
TREE = "7494ea078a05b0b824c3f263260e45c1f78bcfd3"
GUARDS = ("SWAPZ_ROUND120_ORDINARY_FACTS_TEST", "SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST")
GLUE = "mm/round098-swapz"
CORE = {"dm_swapz_ordinary_origin_snapshot", "dm_swapz_ordinary_map_note"}
PRODUCERS = {"swapz_ordinary_facts_" + name for name in ("active", "mint", "append", "invalidate")}
COLD = {"swapz_ordinary_facts_" + name for name in ("init", "start", "stop", "join", "seal", "export", "lost", "release")}
ORIGIN = "include/linux/swapz_ordinary_origin.h"
TARGET = "94ee1133771ffa225f14912ba260df46d258874b"
HEADER = "ca3d7b3547c8970ebabc0a92a5c4bf0366bed3c2"
PATCH = "e43f70e1a08c90805af80aa3d6ffdc537cc5489d"
PATCH_R122 = "65a7e1c7f2497093cb1d38ec184fb3f01d3cad26"
# Each helper belongs to the checkout from which the historical loader actually
# imports it. Do not resolve these paths relative to a moving branch.
HELPERS = {
    "r121": {"round111-connected-composed-verify.py": "fef867e688b2c8342f4447cc908bd3c13ec34f16"},
    "r111": {"round110-connected-preflight-stage.py": "b2ab565043799e96adc374aeb4cdaacbce45c1df",
             "round110-original-dm-composed-preflight.patch": "61a83b92c43be93d0a3ebffe614de4bc8ebe8660"},
    "composition": {"round109-connected-build-verify.py": "dc6478212a008c9e2eea24b022b69ad17b503366",
                    "round109-original-mm-area-preflight.patch": "3c38d165804cb62c7f0d99e27e1ed303987ec90e"},
    "connected": {
        "round107-dm-final-removal-verify.py": "b6139ba044ce06c71e732187905dab8572415e90",
        "round106-mm-owner-boundary-verify.py": "56bad5e8e15eedebb147981d780d57d3d928da22",
        "round105-mm-admission-join-verify.py": "01ff882ddcdbdd27da6b354a078921169aebce38",
        "round104-mm-core-witness-verify.py": "4e7bea38ad8529eb47eaae8718aacd1c5fbf3fde",
        "round103-external-join-verify.py": "11ae07a68761d11160b649a3503af64eecd3ec4a",
        "round102-unified-stage-verify.py": "20e6681c00ada2e72fc53d5dd6bc8073b1c4bf58",
        "round098-smp-directed-native-compile-verify.py": "96e6750971c182dfe87e6e57eac048c7c3a529b6"},
    "historical": {"round098-smp-directed-native-compile-verify.py": "96e6750971c182dfe87e6e57eac048c7c3a529b6",
                   "round101-mm-retirement-verify.py": "4ead4211a1c33cb003cc75571c7d1e80d06828b8"},
    "frozen": {"round119-pinned-source-transport.py": "aa36a89b28c02f92eddc0b6e369e59886cbe1082",
               "round121-original-bio-ordinary-facts.patch": PATCH,
               "round122-original-bio-native-read.patch": PATCH_R122,
               "round122-target-read-verify.py": "edf631ef4bc32b4451715bf8d2cf67e3a3f84df5"},
}
CHECKOUTS = {
    "frozen": FREEZE, "r121": R121, "r111": "4345f21b1da720e6c8d685c7b232bfcebe635d50",
    "composition": "1ede7cfc7be8e870cadf34afec7a655d4630750e",
    "connected": "6394bf9aec7709744caf294f8bd7e935ca481dcd",
    "historical": "d2baba1bda02b78eb7df265d22c5e9dbee09e2b1",
    "baseline": "5a36cabf0989dfffc75de52a6ab8cc021092ebf6",
}
CONSUMER = "tests/runtime/native/zswap-origin-consumer-source-test.py"
TARGET_TEST = "tests/tools/round122-target-read-verify.py"
CORE_TEST = "tests/runtime/native/round122-original-bio-native-read-test.py"
TEST_PINS = {
    CONSUMER: "0b22157932490a32e99a58cc80408f81a0845ccd",
    "tests/tools/round127-same-kernel-link-verify.py": "2d06ed83d7a07b78089d4ec59a8f80a0ef110b7a",
    "src/kernel/zswap-import-codec.h": "6e1ad279d0384311a4092bdc9a13d5f1f16676e2",
    "src/kernel/zswap-original-extent.c": "533c7d29cafd34b8a1019a2ac2cc7805a081cf9d",
    "src/kernel/zswap-original-extent.h": "5664e6078f7186a7791ea16764f770b8f67d6626",
    "src/kernel/zswap-reclaim-policy.h": "e43e589508ec04e6c278ba17bc75df2690b22a7c",
    "tests/tools/round126-ordinary-link-exports.patch": "a179c18e0b4efe62f72427a2dcb7d69259a2ae96",
    "tests/tools/round126-directed-lifetime-verify.py": "500459d91a00c7550221d11682cbc517f19f383c",
    "tests/tools/round126-original-bio-lifetime.patch": "00c6b7c91f24461243383c6f1c5a339aa3d50428",
    "tests/runtime/native/round126-original-bio-lifetime-test.py": "6b3ffe0bfbbb4a894684df867c5fb5edef618b3a",
    "tests/tools/round125-directed-composition-verify.py": "9ebc45d41ed0156124791f3e507b54972dbe5c6e",
    TARGET_TEST: "edf631ef4bc32b4451715bf8d2cf67e3a3f84df5",
    CORE_TEST: "e2710d4c202257a01dcdb9195577918605dca534",
    "tests/runtime/native/fixtures/round122-target-read.c": "3b9dac08f4983b44c9a83c208794715795554206",
    "docs/handoff/zswapz/round121/agent11-results.json": "ab212d19a4bcb5fd123779397663f1f7d0c642a9",
    "docs/handoff/zswapz/round122/agent11-results.json": "48498d9dd960a838b3b9d0a06f35c5c1e26fe6e1",
    "src/kernel/dm-target.c": TARGET,
    "src/kernel/native-ordinary-origin.h": HEADER,
    "src/kernel/native-ordinary-facts.c": "e11728d441a6cb87b9ac7a7ef65467c595753041",
    "src/kernel/native-ordinary-facts.h": "345e22a9df7ca1146aa253c34137784043833d9a",
}
ARTIFACT_PINS = {
    "r111-connected-source.diff": "eb83b239cee6e378a7d00f2998f9a7e4bb78371cdaf70f637611b6481ddfe50d",
    "results.json": "9d36b1702eaa3465cfc97137a4bc74c004ffa1dd2c4029ff834fb619c36f4a0c",
    "r121-evidence/r121-connected-source.diff": "53abfa00564919e4bb8271a10f594902112c3aeb0b6db456955dcc9e5166ebf1",
    "r121-evidence/results.json": "7b0a8be51855e5e9678f065c0a5129c6ce91801995afbb5af13b85bc7261bfce",
    "r121-evidence/effective.config": "baa7cf07515c4b99940628ce10959efff5a01a04560e27cb8d10b602a0976a9d",
}

def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()

def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args])

def pin(path, expected):
    require(path.is_file() and not path.is_symlink(), "missing pinned input: " + str(path))
    require(blob(path.read_bytes()) == expected, "blob mismatch: " + str(path))

def pin_selftest():
    with tempfile.TemporaryDirectory(prefix="r128-pin-") as directory:
        root = Path(directory)
        helper = root / "helper.py"
        actual = git(ROOT, "show", R121 + ":tests/tools/round111-connected-composed-verify.py")
        expected = HELPERS["r121"]["round111-connected-composed-verify.py"]
        require(blob(actual) == expected, "actual R121 helper identity")
        for value, marker in ((None, "missing pinned input"), (b"wrong\n", "blob mismatch")):
            if value is not None:
                helper.write_bytes(value)
            try:
                pin(helper, expected)
            except RuntimeError as error:
                require(marker in str(error), "incorrect pin failure")
            else:
                raise RuntimeError("missing/wrong helper was accepted")
        helper.write_bytes(actual)
        pin(helper, expected)
        ast.parse(helper.read_bytes())
    print("R128_PREFLIGHT_NEGATIVES missing=REJECTED wrong=REJECTED exact=PASS", flush=True)

def preflight(roots, old111, old121, transport):
    pin_selftest()
    ast.parse(Path(__file__).read_bytes())
    require(git(ROOT, "rev-parse", "HEAD^").decode().strip() == TASK, "immutable task parent")
    for name, expected in CHECKOUTS.items():
        require(git(roots[name], "rev-parse", "HEAD").decode().strip() == expected, "checkout identity " + name)
        require(not git(roots[name], "status", "--porcelain", "--untracked-files=all"), "dirty checkout " + name)
    for name, entries in HELPERS.items():
        for relative, expected in entries.items():
            path = roots[name] / "tests/tools" / relative
            pin(path, expected)
            if path.suffix == ".py":
                ast.parse(path.read_bytes())
    for relative, expected in TEST_PINS.items():
        path = roots["frozen"] / relative
        pin(path, expected)
        if path.suffix == ".py":
            ast.parse(path.read_bytes())
    for relative, expected in ARTIFACT_PINS.items():
        path = (old121 if relative.startswith("r121-evidence/") else old111) / relative
        require(path.is_file() and sha(path) == expected, "artifact input " + relative)
    # Confirm the exact retained Linux transport before restoring any source.
    manifest_path = transport / "manifest.json"
    require(sha(manifest_path) == "9648dd50e1966ec1f8a2afe9282638e404b0b44f4bba0d4888f8aa714ec6d336",
            "R119 manifest digest")
    manifest = json.loads(manifest_path.read_text())
    require(manifest["commit"] == LINUX and manifest["tree"] == TREE and
            manifest["tracked"] == 97310 and manifest["reachable_objects"] == 102990 and
            manifest["pack_sha256"] == "4fc2d4dd45fb0a95f95a1b39c8c005b60fc6b1c98fb0d177365a74d42cdf55c5" and
            len(manifest["files"]) == 12 and len(manifest["chunks"]) == 18,
            "R119 source manifest identity")
    for index, chunk in enumerate(manifest["chunks"]):
        require(chunk["name"] == f"chunk-{index:02d}.packpart", "R119 chunk name/order")
        path = transport / chunk["name"]
        require(path.is_file() and not path.is_symlink() and path.stat().st_size == chunk["bytes"] and
                sha(path) == chunk["sha256"], "R119 chunk digest " + chunk["name"])
    for tool in ("git", "gcc", "clang", "make", "ld", "nm", "readelf", "objdump", "flex", "bison", "bc", "pkg-config", "openssl", "perl"):
        require(shutil.which(tool), "missing prerequisite " + tool)
    from elftools.elf.elffile import ELFFile
    require(ELFFile is not None, "DWARF parser unavailable")
    subprocess.run(["pkg-config", "--exists", "libelf", "openssl"], check=True)
    config = (old121 / "r121-evidence/effective.config").read_text()
    require("CONFIG_SWAPZ_ORIGINAL_MM_CARRIER_TEST=y" in config and "CONFIG_MODULES=y" in config
            and "CONFIG_SMP=y" in config and "CONFIG_ZSWAP=y" in config, "effective config prerequisite")
    print("R128_PREFLIGHT_PASS exact helpers/artifacts/AST/dependencies/config", flush=True)


def strip_guard(data, directive):
    result = []
    depth = 0
    for line in data.splitlines(keepends=True):
        stripped = line.lstrip()
        if depth:
            if re.match(rb"#\s*if(?:def|ndef)?\b", stripped):
                depth += 1
            elif re.match(rb"#\s*endif\b", stripped):
                depth -= 1
        elif stripped.rstrip(b"\r\n") == directive:
            depth = 1
        else:
            result.append(line)
    require(depth == 0, "unbalanced development guard")
    return b"".join(result)

def layouts(path, names):
    from elftools.elf.elffile import ELFFile
    found = {}
    with path.open("rb") as stream:
        dwarf = ELFFile(stream).get_dwarf_info()
        for unit in dwarf.iter_CUs():
            for die in unit.iter_DIEs():
                if die.tag != "DW_TAG_structure_type":
                    continue
                attrs = die.attributes
                name = attrs.get("DW_AT_name")
                size = attrs.get("DW_AT_byte_size")
                if not name or not size or name.value.decode() not in names:
                    continue
                members = []
                for child in die.iter_children():
                    if child.tag != "DW_TAG_member":
                        continue
                    a = child.attributes
                    if "DW_AT_name" in a and "DW_AT_data_member_location" in a:
                        members.append([a["DW_AT_name"].value.decode(), a["DW_AT_data_member_location"].value])
                value = {"size": size.value, "members": members}
                key = name.value.decode()
                require(key not in found or found[key] == value, "inconsistent DWARF layout " + key)
                found[key] = value
    return found

R125_SOURCE = "63956b05c975364f0d4d55fdd6a533b63960f51b"
R125_ZIP = "e37835ab4d8af150c620f128b7a8bdf2ffff54bd8e50b070d52e41bf851b87b9"
R125_MANIFEST = "ad86e796d2d5c97ddd20b7b5709ea17b12c10b026ccfba5bbc10f71536af91c0"
R125_DIFF = "26ecaf44cd3fa88e1988de0d152ad4f4557063f76d7b450609561d0aadab5f52"
LIFETIME = {
    "drivers/md/dm.c": ("8f7e48c079a0de859af95b137a9f6cb1c4558f60", "25a0534d818a11c492ca5a077149c9fcec79048e"),
    ORIGIN: ("eda762be64efadc4fde1114f0cb3b62522572c1e", "a5ad7a54889ad37cfe244b7933c9a23cca380604"),
    "mm/page_io.c": ("4ae32889c3597556e44c980f0e60d74f147ed1ee", "a66bd7dc4a05df19ba0eeeeca3607f75ee695824"),
    "mm/swapz-trial-terminal.inc": ("abbeb9e6bb436cf0767dfb1e8665f9170f59c6e4", "d602dc8b606819ece6cf2939b28d89bea2651d5b"),
}
GUARD_OFF_PATHS = (
    "block/bio.c", "drivers/md/dm-core.h", "drivers/md/dm.c",
    "include/linux/blk_types.h", "include/linux/swapz_mm_carrier.h",
    "mm/page_io.c", GLUE + "/native-observation-controller.c", "mm/swapz-trial-terminal.inc",
)
RETAINED = {"swapz_mm_ordinary_sio_retained", "swapz_mm_ordinary_dm_retained"}
NEW_OBJECTS = {"dm", "page-io", "zswap", "target"}

def verify_r125(archive, config):
    require(sha(archive) == R125_ZIP, "R125 archive digest")
    with zipfile.ZipFile(archive) as zipped:
        names = zipped.namelist()
        require(len(names) == 235 and len(set(names)) == len(names) and zipped.testzip() is None,
                "R125 ZIP census/CRC")
        def member(name):
            matches = [entry for entry in names if entry == name or entry == "r125-evidence/" + name]
            require(len(matches) == 1, "R125 member " + name)
            return zipped.read(matches[0])
        manifest_bytes = member("results.json")
        diff = member("r125-connected-source.diff")
        require(hashlib.sha256(manifest_bytes).hexdigest() == R125_MANIFEST and
                hashlib.sha256(diff).hexdigest() == R125_DIFF, "R125 source members")
        result = json.loads(manifest_bytes)
        require(result["tested_commit"] == R125_SOURCE and
                result["status"] == "PASS_DIRECTED_OBJECTS_ONLY_LINK_NOT_QUALIFIED" and
                result["first_error"] is None and len(result["objects"]) == 16 and
                len(result["linux_stage"]) == 37 and len(result["module_stage"]) == 59,
                "R125 manifest identity/census")
        for mode in ("off", "on"):
            require(member(mode + ".config") == config.read_bytes(), "R125 config " + mode)
        for name, metadata in result["objects"].items():
            data = member(name + ".o")
            image = metadata["image"]
            require(metadata["exit"] == 0 and blob(data) == image["blob"] and
                    hashlib.sha256(data).hexdigest() == image["sha256"], "R125 historical object " + name)
        for command in result["commands"]:
            require(hashlib.sha256(member(command["log"])).hexdigest() == command["sha256"],
                    "R125 historical command " + command["label"])
        require(len(result["commands"]) == 38, "R125 command census")
        for mode in ("off", "on"):
            code = member(mode + "-controller-admission.txt").decode()
            require(re.search(r"\$0x(?:fffffff3|fffffffffffffff3),\s*%[er]ax", code),
                    "historical controller EACCES " + mode)
    print("R128_R125_SOURCE_RECEIPT verified ZIP/CRC/manifest/diff/config/16 objects/38 logs", flush=True)
    return result, diff

LINK_GUARD = "SWAPZ_ROUND126_ORDINARY_LINK_TEST"
LINK_PATCH = "a179c18e0b4efe62f72427a2dcb7d69259a2ae96"
LINK_DM = "9d335f61bdeee80aa3f25875c756962b9427d5e1"
R126_SOURCE = "1d59c2ad7988dc976afe72af9cd906d655d4c036"
R126_ZIP = "eba4b6da070a133e1f2ab70442624d536b51a2d84fa5ecdb0c107e394743051f"
R126_MANIFEST = "78828b51f79e60668ff1ba7e9e41df264cb7d9aa77228406b65191f7f97ca4e2"
R126_DIFF = "7966fd99006b55c9536578c53734b0721afed633aa5fdeda2626215c5aa7a1ce"
CONFIG_SHA = "baa7cf07515c4b99940628ce10959efff5a01a04560e27cb8d10b602a0976a9d"

def verify_r126(archive, config):
    require(sha(archive) == R126_ZIP and sha(config) == CONFIG_SHA, "R126 archive/config digest")
    with zipfile.ZipFile(archive) as zipped:
        names = zipped.namelist()
        require(len(names) == 202 and len(set(names)) == len(names) and zipped.testzip() is None,
                "R126 ZIP census/CRC")
        def member(name):
            matches = [entry for entry in names if entry == name or entry == "r126-evidence/" + name]
            require(len(matches) == 1, "R126 member " + name)
            return zipped.read(matches[0])
        raw = member("results.json")
        diff = member("r126-connected-source.diff")
        require(hashlib.sha256(raw).hexdigest() == R126_MANIFEST and
                hashlib.sha256(diff).hexdigest() == R126_DIFF, "R126 source members")
        result = json.loads(raw)
        require(result["tested_commit"] == R126_SOURCE and
                result["status"] == "PASS_LIFETIME_DIRECTED_OBJECTS_ONLY_LINK_NOT_QUALIFIED" and
                result["first_error"] is None and len(result["objects"]) == 8 and
                len(result["historical_unchanged_objects"]) == 8 and
                len(result["linux_stage"]) == 37 and len(result["module_stage"]) == 59,
                "R126 manifest identity/census")
        for mode in ("off", "on"):
            require(member(mode + ".config") == config.read_bytes(), "R126 config " + mode)
        for name, metadata in result["objects"].items():
            data = member(name + ".o")
            image = metadata["image"]
            require(metadata["exit"] == 0 and len(data) == image["bytes"] and blob(data) == image["blob"] and
                    hashlib.sha256(data).hexdigest() == image["sha256"], "R126 historical object " + name)
        require(len(result["commands"]) == 32, "R126 command census")
        for command in result["commands"]:
            require(command["exit"] == 0 and hashlib.sha256(member(command["log"])).hexdigest() == command["sha256"],
                    "R126 historical command " + command["label"])
        require(result["guard_off_composed"]["count"] == 8 and
                result["lifetime-baseline"]["cases"] == 45 and result["lifetime-candidate"]["cases"] == 51,
                "historical lifetime receipt")
        require(all(result["linux_stage"][path]["blob"] == pins[1] for path, pins in LIFETIME.items()),
                "R126 lifetime postimages")
        for label in ("off-dm", "off-target"):
            require(not any(name in member(label + "-symbols.txt").decode() for name in CORE),
                    "R126 historical guard-off symbol absence")
    print("R128_R126_RECEIPT ZIP/CRC/source/config/8 objects/32 logs verified", flush=True)
    return result, diff

def elf_export_records(path):
    # Actual kernel-generated symvers is checked separately; these are the
    # actual ELF export section relocations, not source-name substitutes.
    from elftools.elf.elffile import ELFFile
    from elftools.elf.relocation import RelocationSection
    with path.open("rb") as stream:
        elf = ELFFile(stream)
        records = {}
        for section in elf.iter_sections():
            if not isinstance(section, RelocationSection):
                continue
            target = elf.get_section(section["sh_info"])
            if target.name != ".export_symbol":
                continue
            table = elf.get_section(section["sh_link"])
            for relocation in section.iter_relocations():
                symbol = table.get_symbol(relocation["r_info_sym"]).name
                if symbol in CORE:
                    records[symbol] = records.get(symbol, 0) + 1
        return records

def read_symvers(path):
    rows = {}
    for line in path.read_text().splitlines():
        fields = line.split("\t")
        require(len(fields) == 5, "unexpected Module.symvers schema")
        crc, symbol, owner, export, namespace = fields
        require(symbol not in rows, "duplicate kernel export " + symbol)
        rows[symbol] = {"crc": crc, "owner": owner, "export": export, "namespace": namespace}
    return rows

R127_SOURCE = "5dff147f77868045c8dcd1e9e5cbef2b2a5e9b0f"
R127_ZIP = "2247d59e20b1f7f7a9e78c7469498f9993745287eb777870e23ff2a8dc18d058"
R127_MANIFEST = "185f9ba5d340ed1ba144f418c4c30ff7c2ae44b2815993fbacd770cb17d5026f"
R127_DIFF = "7193bb94eaef4ef0495d968e261d73cf3aa5d4ec6e631d0f4a9f40ce6f195b73"
# Exact, deliberately small VM-facing configuration request. Kconfig computes
# dependency closure; record the complete effective delta rather than guessing it.
VM_OPTIONS = {
    "BLK_DEV_INITRD": "external initramfs",
    "RD_GZIP": "gzip-compressed initramfs",
    "BINFMT_ELF": "ELF userspace",
    "BINFMT_SCRIPT": "interpreter scripts",
    "PROC_FS": "process and swap observation",
    "SYSFS": "kernel object observation",
    "DEVTMPFS": "volatile device nodes",
    "TMPFS": "temporary/shmem filesystem",
    "SHMEM": "native shmem",
    "CGROUPS": "cgroup hierarchy",
    "MEMCG": "memory control",
    "PSI": "pressure accounting",
    "TTY": "console infrastructure",
    "SERIAL_8250": "x86 serial console",
    "SERIAL_8250_CONSOLE": "serial console",
    "PCI": "virtual PCI transport",
    "VIRTIO_MENU": "virtio driver menu",
    "VIRTIO": "virtio core",
    "VIRTIO_PCI": "virtio PCI",
    "VIRTIO_BLK": "virtual block backing capability",
    "BLK_DEV": "block driver menu",
    "BLK_DEV_LOOP": "synthetic loop backing capability",
    "CRYPTO_LZO": "original LZO codec",
    "CRYPTO_LZ4": "original LZ4 codec",
    "CRYPTO_ZSTD": "original ZSTD codec",
}
RETAIN_OPTIONS = {
    "X86_64": "y", "SMP": "y", "SWAP": "y", "ZSWAP": "y",
    "ZSMALLOC": "y", "ZSWAP_DEFAULT_ON": "n", "ZSWAP_SHRINKER_DEFAULT_ON": "n",
    "ZSWAP_COMPRESSOR_DEFAULT": '"lzo"', "BLK_DEV_DM": "y", "MODULES": "y",
    "MODULE_UNLOAD": "y", "MODULE_FORCE_LOAD": "n", "MODULE_FORCE_UNLOAD": "n",
    "MODULE_ALLOW_MISSING_NAMESPACE_IMPORTS": "n", "SWAPZ_ORIGINAL_MM_CARRIER_TEST": "y",
    "MODVERSIONS": "n", "MODULE_SIG": "n", "LOCALVERSION_AUTO": "n",
}
DORMANT_EXCLUDED = ("zswap-import-codec.h", "zswap-original-extent.c",
                    "zswap-original-extent.h", "zswap-reclaim-policy.h")

def verify_r127(archive, config):
    require(archive.stat().st_size == 43277731 and sha(archive) == R127_ZIP and
            sha(config) == CONFIG_SHA, "R127 archive/config digest")
    with zipfile.ZipFile(archive) as zipped:
        names = zipped.namelist()
        require(len(names) == 202 and len(set(names)) == len(names) and zipped.testzip() is None,
                "R127 ZIP census/CRC")
        def member(name):
            matches = [entry for entry in names if entry == name or entry == "r127-evidence/" + name]
            require(len(matches) == 1, "R127 member " + name)
            return zipped.read(matches[0])
        raw, diff = member("results.json"), member("r127-connected-source.diff")
        require(hashlib.sha256(raw).hexdigest() == R127_MANIFEST and
                hashlib.sha256(diff).hexdigest() == R127_DIFF, "R127 manifest/diff")
        result = json.loads(raw)
        require(result["tested_commit"] == R127_SOURCE and
                result["status"] == "PASS_SAME_KERNEL_LINK_MODPOST_ONLY_NO_RUNTIME" and
                result["first_error"] is None and result["full_build_attempts"] == 1 and
                all(result[key] == "PASS" for key in ("full_kernel_link", "module_link", "modpost")) and
                result["eacces"] == "PASS_BOTH_ACTUAL" and
                len(result["linux_stage"]) == 37 and len(result["module_stage"]) == 59 and
                len(result["module_imports"]) == 132 and not result["unresolved_module_imports"],
                "R127 terminal manifest")
        require(member("effective.config") == config.read_bytes(), "R127 exact minimal config")
        images = {"vmlinux": result["kernel_images"]["vmlinux"],
                  "kernel-Module.symvers": result["kernel_images"]["Module.symvers"]}
        images.update({filename: result["objects"][label]["image"] for filename, label in
                       (("dm-swapz.ko", "module"), ("dm-swapz.o", "composite"),
                        ("dm-target.o", "target"), ("dm.o", "dm"))})
        for name, image in images.items():
            data = member(name)
            require(len(data) == image["bytes"] and blob(data) == image["blob"] and
                    hashlib.sha256(data).hexdigest() == image["sha256"], "R127 historical image " + name)
        require(len(result["commands"]) == 52, "R127 command census")
        for command in result["commands"]:
            require(command["exit"] == 0 and hashlib.sha256(member(command["log"])).hexdigest() == command["sha256"],
                    "R127 historical command " + command["label"])
        require(not any(Path(name).name == "bzImage" for name in names), "unexpected historical boot image")
    print("R128_R127_RECEIPT verified ZIP/CRC/manifest/diff/config/6 images/52 logs", flush=True)
    return result, diff

def config_values(path):
    values = {}
    for line in path.read_text().splitlines():
        match = re.fullmatch(r"CONFIG_([A-Za-z0-9_]+)=(.*)", line)
        if match:
            name, value = match.groups()
        else:
            match = re.fullmatch(r"# CONFIG_([A-Za-z0-9_]+) is not set", line)
            if not match:
                continue
            name, value = match.group(1), "n"
        require(name not in values, "duplicate config symbol " + name)
        values[name] = value
    return values

def check_config(before, after):
    for name in VM_OPTIONS:
        require(after.get(name) == "y", "VM configuration dependency unresolved: " + name)
    for name, value in RETAIN_OPTIONS.items():
        require(before.get(name, "n") == value and after.get(name, "n") == value,
                "retained config invariant " + name)
    require(after.get("INITRAMFS_SOURCE", '""') == '""', "unexpected embedded initramfs input")
    delta = [{"symbol": name, "before": before.get(name), "after": after.get(name),
              "reason": VM_OPTIONS.get(name, "Kconfig dependency/default closure")}
             for name in sorted(before.keys() | after.keys()) if before.get(name) != after.get(name)]
    require(delta and all(before.get(name, "n") != "y" for name in
                         ("BLK_DEV_INITRD", "BINFMT_ELF", "CGROUPS", "TMPFS", "SERIAL_8250", "VIRTIO")),
            "not a distinct expanded config")
    return delta

def check_bzimage(path):
    # Inspect the real x86 boot protocol header, never execute the image.
    with path.open("rb") as stream:
        header = stream.read(4096)
    require(len(header) == 4096 and header[0x1fe:0x200] == b"\x55\xaa" and
            header[0x202:0x206] == b"HdrS", "invalid x86 boot image header")
    protocol = int.from_bytes(header[0x206:0x208], "little")
    xloadflags = int.from_bytes(header[0x236:0x238], "little")
    setup = (header[0x1f1] or 4) + 1
    require(protocol >= 0x20c and xloadflags & 1 and path.stat().st_size > setup * 512,
            "not a valid x86_64 boot-protocol payload")
    return {"protocol": hex(protocol), "xloadflags": hex(xloadflags), "setup_bytes": setup * 512,
            "size": path.stat().st_size, "executed": False}

def main():
    os.umask(0o077)
    frozen, r121, r111, composition, connected, historical, baseline, linux, old111, old121, transport, r125_zip, r126_zip, r127_zip, scratch, evidence = (
        Path(x).resolve() for x in sys.argv[1:])
    roots = dict(zip(CHECKOUTS, (frozen, r121, r111, composition, connected, historical, baseline)))
    scratch.mkdir()
    evidence.mkdir()
    state = {"round": 128, "agent": 10, "status": "BLOCKED", "source_freeze": FREEZE,
             "task": TASK, "linux": LINUX, "linux_tree": TREE, "AUTH": 0, "phase_a": "BLOCKED",
             "runtime": "NOT_RUN", "native": "NO_GO", "physical": "NO_GO", "experimental": "OFF",
             "full_build_attempts": 0, "full_kernel_link": "NOT_RUN", "modpost": "NOT_RUN",
             "module_link": "NOT_RUN", "first_error": None, "commands": [], "completed_steps": [],
             "objects": {}, "stage": "NOT_RUN", "failures": [], "read_qualification": "FROZEN_R122_SOURCE_ONLY_NO_NATIVE_RUNTIME"}
    def failure(label, first, rc=None):
        entry = {"step": label, "first": first[:500], "exit": rc}
        state["failures"].append(entry)
        if state["first_error"] is None:
            state["first_error"] = entry
        print("R128_FAIL " + label + " " + first[:500], flush=True)

    def step(label, argv, cwd=None, timeout=900, allow_failure=False):
        log = evidence / (label + ".log")
        print("R128_BEGIN " + label, flush=True)
        with log.open("wb") as stream:
            try:
                rc = subprocess.run(argv, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout).returncode
            except subprocess.TimeoutExpired:
                rc = 124
        state["commands"].append({"label": label, "argv": list(map(str, argv)), "exit": rc,
                                  "log": log.name, "sha256": sha(log)})
        if rc:
            lines = log.read_text(errors="replace").splitlines()
            first = next((l.strip() for l in lines if re.search(r"fatal error:|error:|Error [0-9]|FAIL|not found|Permission denied|AssertionError:|RuntimeError:", l)), next((l.strip() for l in reversed(lines) if l.strip()), "exit " + str(rc)))
            failure(label, first, rc)
            if not allow_failure:
                raise RuntimeError(label + " exit " + str(rc))
        else:
            state["completed_steps"].append(label)
            print("R128_PASS " + label, flush=True)
        return rc

    def apply(label, patch, args=()):
        step(label, ["git", "apply", "--index", "--unidiff-zero", "--whitespace=error",
                     *args, str(patch)], linux)

    def manifest(root, entries, helper):
        return {name: helper.image(root / name) for name in sorted(entries)}

    try:
        preflight(roots, old111, old121, transport)
        state["preflight"] = "PASS"
        state["tested_commit"] = git(ROOT, "rev-parse", "HEAD").decode().strip()
        require(git(frozen, "rev-parse", "HEAD", "HEAD^{tree}", "HEAD:src/kernel").decode().splitlines() ==
                [FREEZE, "2a3d346dd1c666c374cf53a6cdd27768b6ebcb61", "dc6a90ca795ee681c5016a914c67ead3e653c7e2"], "frozen R122 identity")
        require(git(linux, "rev-parse", "HEAD", "HEAD^{tree}").decode().splitlines() == [LINUX, TREE] and
                len(git(linux, "ls-files", "-z").split(b"\0")) - 1 == 97310 and
                not git(linux, "status", "--porcelain"), "Linux identity/census")
        for key in ("KBUILD_MODPOST_WARN", "KBUILD_EXTRA_SYMBOLS"):
            require(not os.environ.get(key), "forbidden environment " + key)
        prior_path = r121 / "tests/tools/round111-connected-composed-verify.py"
        pin(prior_path, "fef867e688b2c8342f4447cc908bd3c13ec34f16")
        spec = importlib.util.spec_from_file_location("r111", prior_path)
        prior = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(prior)
        prior.symbol_census_selftest()
        # Reuse the independently inspected exact-frozen consumer receipt, not an earlier candidate.
        state["existing_consumer_source_ci"] = {"source": "a1106263bbbc1ed03ed06fe1e1f8162916c68d9c", "matched_freeze": FREEZE, "consumer_blob": TEST_PINS[CONSUMER], "run": 46246809424,
            "jobs": [141295701702, 141295701435], "controls_per_job": 61,
            "conclusion": "PASS_HISTORICAL_BLOB_MATCHED_CI", "new_execution": False}
        # The complete suite is already qualified on this exact frozen input.
        # Do not repeat the historical run or count it as a new execution.
        r111diff = old111 / "r111-connected-source.diff"
        r111manifest = old111 / "results.json"
        artifact = old121 / "r121-evidence"
        r120diff = artifact / "r121-connected-source.diff"
        r120manifest = artifact / "results.json"
        for path, digest in ((r111diff, "eb83b239cee6e378a7d00f2998f9a7e4bb78371cdaf70f637611b6481ddfe50d"),
                             (r111manifest, "9d36b1702eaa3465cfc97137a4bc74c004ffa1dd2c4029ff834fb619c36f4a0c"),
                             (r120diff, "53abfa00564919e4bb8271a10f594902112c3aeb0b6db456955dcc9e5166ebf1"),
                             (r120manifest, "7b0a8be51855e5e9678f065c0a5129c6ce91801995afbb5af13b85bc7261bfce")):
            require(sha(path) == digest, "artifact digest " + path.name)
        accepted, old = (json.loads(x.read_text()) for x in (r111manifest, r120manifest))
        require(old["status"] == "PASS_CONNECTED_COMPILE_LINK_ONLY" and old["source_freeze"] == R120, "R120 manifest identity")
        module = scratch / "module"
        apply("r111-artifact-check", r111diff, ("--check",))
        helper = prior.stage(state, evidence, r111, composition, connected, historical, baseline, linux, module)
        require(state["linux_stage"] == accepted["linux_stage"] and state["module_stage"] == accepted["module_stage"],
                "R111 exact stage mismatch")
        require(manifest(linux, accepted["linux_stage"], helper) == accepted["linux_stage"], "R111 staged bytes")
        apply("r111-artifact-reverse-check", r111diff, ("--reverse", "--check"))
        apply("r111-artifact-reverse", r111diff, ("--reverse",))
        require(not git(linux, "status", "--porcelain"), "R111 reverse clean source")
        # Recover genuine R120 guard-off reference bytes, then restore the exact
        # independently qualified R125 staged source. No historical build runs.
        apply("r120-reference-check", r120diff, ("--check",))
        apply("r120-reference-apply", r120diff)
        require(manifest(linux, old["linux_stage"], helper) == old["linux_stage"], "R120 reference identity")
        guard_reference = {name: (linux / name).read_bytes() for name in GUARD_OFF_PATHS}
        apply("r120-reference-reverse-check", r120diff, ("--reverse", "--check"))
        apply("r120-reference-reverse", r120diff, ("--reverse",))
        require(not git(linux, "status", "--porcelain"), "R120 reverse clean")
        config = artifact / "effective.config"
        require(helper.image(config) == old["config"], "prior effective config hash")
        receipt, baseline_diff = verify_r125(r125_zip, config)
        state["historical_r125"] = {"source": R125_SOURCE, "run": 46252577224,
            "job": 141313958364, "artifact": 15306896692, "zip_sha256": R125_ZIP,
            "manifest_sha256": R125_MANIFEST, "diff_sha256": R125_DIFF,
            "object_count": 16, "new_compile": False, "controller_eacces": "PASS_HISTORICAL"}
        diff_path = scratch / "r125-baseline.diff"
        diff_path.write_bytes(baseline_diff)
        for label, args, applied in (
            ("check", ("--check",), False), ("apply", (), True),
            ("reverse-check", ("--reverse", "--check"), True),
            ("reverse", ("--reverse",), False), ("reapply", (), True),
        ):
            apply("r125-baseline-" + label, diff_path, args)
            if applied:
                require(manifest(linux, receipt["linux_stage"], helper) == receipt["linux_stage"], "R125 Linux postimages " + label)
                require(set(git(linux, "diff", "--cached", "--name-only").decode().splitlines()) == set(receipt["linux_stage"]), "R125 Linux census")
            else:
                require(not git(linux, "status", "--porcelain"), "R125 clean preimage " + label)
        require(hashlib.sha256(git(linux, "diff", "--cached", "--binary")).hexdigest() == R125_DIFF,
                "R125 reproduced staged diff")
        for name, pins in LIFETIME.items():
            pin(linux / name, pins[0])
        lifetime_test = frozen / "tests/runtime/native/round126-original-bio-lifetime-test.py"
        lifetime = frozen / "tests/tools/round126-original-bio-lifetime.patch"
        pin(lifetime, "00c6b7c91f24461243383c6f1c5a339aa3d50428")
        for label, args, side in (
            ("check", ("--check",), 0), ("apply", (), 1),
            ("reverse-check", ("--reverse", "--check"), 1),
            ("reverse", ("--reverse",), 0), ("reapply", (), 1),
        ):
            apply("lifetime-" + label, lifetime, args)
            for name, pins in LIFETIME.items():
                pin(linux / name, pins[side])
            for name, metadata in receipt["linux_stage"].items():
                if name not in LIFETIME:
                    pin(linux / name, metadata["blob"])
        state["lifetime_postimages"] = {name: pins[1] for name, pins in LIFETIME.items()}
        directive = b"#ifdef SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST"
        for name, original in guard_reference.items():
            require(strip_guard((linux / name).read_bytes(), directive) == original, "composed guard-off " + name)
        state["guard_off_composed"] = {"count": 8, "paths": list(GUARD_OFF_PATHS)}
        shutil.copyfile(lifetime, evidence / "r126-lifetime.patch")
        target = frozen / "src/kernel/dm-target.c"
        header = frozen / "src/kernel/native-ordinary-origin.h"
        pin(target, TARGET)
        pin(header, HEADER)
        require(strip_guard(target.read_bytes(), b"#if defined(SWAPZ_ROUND120_ORDINARY_FACTS_TEST) && defined(SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST)") ==
                git(frozen, "show", R120 + ":src/kernel/dm-target.c"), "guard-off target source mismatch")
        state["guard_off_target_source"] = "PASS_EXACT_R120_ACTIVE"
        shutil.copyfile(target, module / target.name)
        for name, digest in (("native-ordinary-facts.c", "e11728d441a6cb87b9ac7a7ef65467c595753041"),
                             ("native-ordinary-facts.h", "345e22a9df7ca1146aa253c34137784043833d9a")):
            pin(frozen / "src/kernel" / name, digest)
        require((linux / GLUE / "native-ordinary-facts.c").read_bytes().startswith((frozen / "src/kernel/native-ordinary-facts.c").read_bytes()), "recorder prefix")
        pin(linux / GLUE / "native-ordinary-facts.h", "345e22a9df7ca1146aa253c34137784043833d9a")
        shutil.copyfile(linux / GLUE / "native-ordinary-facts.h", module / "native-ordinary-facts.h")
        # Frozen R122 already forwards the canonical native header. Keep its bytes.
        shutil.copyfile(header, module / header.name)
        pin(module / header.name, HEADER)
        require(header.read_bytes().count(b"#include <linux/swapz_ordinary_origin.h>") == 1,
                "canonical forwarding include")
        state["canonical_header"] = {"module": HEADER, "linux": LIFETIME[ORIGIN][1],
                                     "staging_adaptation": False}
        shutil.copyfile(header, evidence / "module-origin-header.h")
        step("staged-diff-check", ["git", "diff", "--cached", "--check"], linux)
        require(not git(linux, "diff", "--name-only") and not git(linux, "ls-files", "--others", "--exclude-standard"), "unstaged Linux source")
        names = set(git(linux, "diff", "--cached", "--name-only").decode().splitlines())
        require(names == set(receipt["linux_stage"]), "candidate staged path census")
        state["linux_stage"] = manifest(linux, names, helper)
        state["module_stage"] = {x.name: helper.image(x) for x in sorted(module.iterdir())}
        require(state["module_stage"] == receipt["module_stage"], "exact historical 59 module source postimages")
        for name, image in receipt["linux_stage"].items():
            if name not in LIFETIME:
                require(state["linux_stage"][name] == image, "unchanged Linux stage " + name)
        accepted126, diff126 = verify_r126(r126_zip, config)
        require(git(linux, "diff", "--cached", "--binary") == diff126 and
                state["linux_stage"] == accepted126["linux_stage"] and
                state["module_stage"] == accepted126["module_stage"], "exact R126 composed source census")
        state["historical_r126"] = {"source": R126_SOURCE, "run": 46264912429, "job": 141352632393,
            "artifact": 15311676273, "zip_sha256": R126_ZIP, "manifest_sha256": R126_MANIFEST,
            "diff_sha256": R126_DIFF, "new_compile": False, "host_baseline": 45, "host_candidate": 51,
            "guard_off_objects": 4, "guard_on_objects": 4, "unchanged_receipts": 8}
        export_patch = frozen / "tests/tools/round126-ordinary-link-exports.patch"
        pin(export_patch, LINK_PATCH)
        dm_path = linux / "drivers/md/dm.c"
        original_dm = dm_path.read_bytes()
        for label, args, expected in (
            ("check", ("--check",), LIFETIME["drivers/md/dm.c"][1]),
            ("apply", (), LINK_DM), ("reverse-check", ("--reverse", "--check"), LINK_DM),
            ("reverse", ("--reverse",), LIFETIME["drivers/md/dm.c"][1]),
            ("reapply", (), LINK_DM),
        ):
            apply("export-" + label, export_patch, args)
            pin(dm_path, expected)
        inserted = (b"#ifdef SWAPZ_ROUND126_ORDINARY_LINK_TEST\n"
                    b"/* Compile/link qualification only; the original-owner checks stay above. */\n"
                    b"EXPORT_SYMBOL_GPL(dm_swapz_ordinary_origin_snapshot);\n"
                    b"EXPORT_SYMBOL_GPL(dm_swapz_ordinary_map_note);\n#endif\n\n")
        require(dm_path.read_bytes().count(inserted) == 1 and
                dm_path.read_bytes().replace(inserted, b"", 1) == original_dm,
                "independent link guard byte equivalence")
        require(strip_guard(dm_path.read_bytes(), b"#ifdef SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST") ==
                guard_reference["drivers/md/dm.c"], "composed DM guard-off bytes")
        for name, metadata in accepted126["linux_stage"].items():
            pin(linux / name, LINK_DM if name == "drivers/md/dm.c" else metadata["blob"])
        state["linux_stage"] = manifest(linux, names, helper)
        state["export_overlay"] = {"blob": LINK_PATCH, "post": LINK_DM,
            "guard": LINK_GUARD, "new_exports": sorted(CORE), "guard_off_source": "PASS_EXACT"}
        step("export-staged-diff-check", ["git", "diff", "--cached", "--check"], linux)
        require(not git(linux, "diff", "--name-only") and not git(linux, "ls-files", "--others", "--exclude-standard"),
                "unstaged Linux source after export overlay")
        candidate_diff = git(linux, "diff", "--cached", "--binary")
        historical127, diff127 = verify_r127(r127_zip, config)
        require(candidate_diff == diff127 and state["linux_stage"] == historical127["linux_stage"] and
                state["module_stage"] == historical127["module_stage"], "exact R127 historical source stage")
        state["historical_r127"] = {"source": R127_SOURCE, "run": 46273232564, "job": 141378615279,
            "artifact": 15315023191, "zip_sha256": R127_ZIP, "manifest_sha256": R127_MANIFEST,
            "diff_sha256": R127_DIFF, "config_sha256": CONFIG_SHA, "new_compile": False}
        state["excluded_dormant_sources"] = {}
        for filename in DORMANT_EXCLUDED:
            current = TEST_PINS["src/kernel/" + filename]
            staged = state["module_stage"].get(filename, {}).get("blob")
            require(staged != current, "unexpected current source staging " + filename)
            state["excluded_dormant_sources"][filename] = {"frozen_blob": current,
                "staged_blob": staged, "reason": "preserve exact R127 linked source; not current-source qualification"}
        (evidence / "r128-connected-source.diff").write_bytes(candidate_diff)
        state["candidate_diff_sha256"] = hashlib.sha256(candidate_diff).hexdigest()
        shutil.copyfile(export_patch, evidence / "r128-link-exports.patch")
        state["stage"] = "PASS_EXACT_R127_HISTORICAL_STAGE"
        state["compiler"] = subprocess.check_output(["gcc", "--version"], text=True).splitlines()[0]
        state["linker"] = subprocess.check_output(["ld", "--version"], text=True).splitlines()[0]
        require(state["compiler"] == historical127["compiler"] and state["linker"] == historical127["linker"],
                "toolchain drift from R127")
        for key in ("KBUILD_MODPOST_WARN", "KBUILD_EXTRA_SYMBOLS", "KBUILD_MODPOST_NOFINAL", "KBUILD_MODPOST_NOERROR", "KBUILD_MODPOST_FLAGS", "KBUILD_EXTMOD"):
            require(not os.environ.get(key), "forbidden build environment " + key)
        for tool in ("make", "gcc", "ld", "nm", "readelf", "objdump", "objcopy", "modinfo", "ar", "pahole"):
            # BTF is disabled in the exact config; pahole is not needed.
            if tool != "pahole":
                require(shutil.which(tool), "missing link tool " + tool)
        free = shutil.disk_usage(scratch).free
        jobs = max(1, min(4, len(os.sched_getaffinity(0))))
        state["resources"] = {"free_bytes": free, "min_free_bytes": 12 * 1024**3,
            "jobs": jobs, "kernel_timeout_seconds": 3600, "module_timeout_seconds": 900,
            "workflow_timeout_minutes": 90, "monotonic_start": time.monotonic()}
        require(free >= state["resources"]["min_free_bytes"], "insufficient disk for genuine kernel build")
        print("R128_RESOURCES " + json.dumps(state["resources"], sort_keys=True), flush=True)
        output = scratch / "kernel-output"
        output.mkdir()
        shutil.copyfile(config, output / ".config")
        flags = re.sub(r"-I\S+/mm/round098-swapz", "-I" + str(linux / GLUE), historical127["on_flags"])
        # The exact staged inputs are not a clean product checkout. Keep the
        # historical qualification anchor and explicitly deny clean provenance.
        flags, source_count = re.subn(r'-DSWAPZ_BUILD_SOURCE_SHA=\S+',
            lambda _: '-DSWAPZ_BUILD_SOURCE_SHA=\\"' + R127_SOURCE + '\\"', flags)
        flags, clean_count = re.subn(r'-DSWAPZ_BUILD_SOURCE_CLEAN=\S+', '-DSWAPZ_BUILD_SOURCE_CLEAN=0', flags)
        require(source_count == clean_count == 1, "staged provenance flag census")
        state["embedded_provenance"] = {"source": R127_SOURCE, "clean": 0,
            "meaning": "historical staging qualification anchor, not current product provenance"}
        require(all("-D" + guard in flags for guard in (*GUARDS, LINK_GUARD)) and "-Werror" in flags,
                "exact candidate flags")
        state["on_flags"] = flags
        make = ["make", "-C", str(linux), "O=" + str(output), "ARCH=x86_64", "CC=gcc", "KCFLAGS=" + flags]
        shutil.copyfile(config, evidence / "minimal-r127.config")
        config_tool = linux / "scripts/config"
        require(config_tool.is_file(), "missing pinned Kconfig editor")
        step("request-runtime-config", [str(config_tool), "--file", str(output / ".config"),
             *[part for name in VM_OPTIONS for part in ("--enable", name)]])
        shutil.copyfile(output / ".config", evidence / "requested.config")
        step("link-olddefconfig", make + ["olddefconfig"])
        shutil.copyfile(output / ".config", evidence / "effective.config")
        effective_config_sha = sha(output / ".config")
        state["config"] = {"minimal_sha256": CONFIG_SHA, "requested_sha256": sha(evidence / "requested.config"),
            "effective_sha256": effective_config_sha, "requested_options": VM_OPTIONS,
            "retained_options": RETAIN_OPTIONS, "effective_delta": check_config(config_values(config),
                                                                               config_values(output / ".config"))}
        require(effective_config_sha != CONFIG_SHA, "not a new configuration")
        (evidence / "config-delta.json").write_text(json.dumps(state["config"], indent=2, sort_keys=True) + "\n")
        print("R128_CONFIG_DELTA " + json.dumps({"sha256": effective_config_sha,
              "changed": len(state["config"]["effective_delta"])}), flush=True)
        step("link-kernelrelease", make + ["-s", "kernelrelease"])
        release = (evidence / "link-kernelrelease.log").read_text().strip().splitlines()[-1]
        state["kernelrelease"] = release
        require(re.fullmatch(r"[A-Za-z0-9._+-]+", release), "kernel release output")
        # A first real same-kernel build is authorized. No independent repeat
        # of the previous directed builds, no archived objects in the output.
        require(not (output / "Module.symvers").exists() and not (output / "vmlinux").exists(),
                "unexpected pre-existing kernel link inputs")
        state["full_build_attempts"] = 1
        step("same-kernel-bzimage-vmlinux-modules", make + ["-j" + str(jobs), "bzImage", "vmlinux", "modules"], timeout=3600)
        vmlinux = output / "vmlinux"
        symvers = output / "Module.symvers"
        require(vmlinux.is_file() and symvers.is_file() and symvers.stat().st_size > 0,
                "missing genuine kernel link outputs")
        state["full_kernel_link"] = "PASS"
        bzimage = output / "arch/x86/boot/bzImage"
        require(bzimage.is_file(), "missing genuine bzImage")
        state["boot_header"] = check_bzimage(bzimage)
        state["kernel_images"] = {name: helper.image(path) for name, path in
            (("vmlinux", vmlinux), ("Module.symvers", symvers), ("bzImage", bzimage))}
        shutil.copyfile(symvers, evidence / "kernel-Module.symvers")
        shutil.copyfile(bzimage, evidence / "bzImage")
        shutil.copyfile(vmlinux, evidence / "vmlinux")
        state["bzimage"] = "PASS_BUILD_ONLY_NOT_BOOTED"
        # Preserve actual ELF metadata, not a synthetic export list.
        step("kernel-elf-header", ["readelf", "-h", str(vmlinux)])
        step("kernel-symbols", ["nm", str(vmlinux)])
        exports = read_symvers(symvers)
        state["kernel_export_count"] = len(exports)
        state["core_exports"] = {name: exports.get(name) for name in sorted(CORE)}
        for name in CORE:
            require(name in exports and exports[name]["owner"] == "vmlinux" and
                    exports[name]["export"] == "EXPORT_SYMBOL_GPL" and exports[name]["namespace"] == "",
                    "missing or wrong built-in GPL export " + name)
        require(not RETAINED & exports.keys() and not COLD & exports.keys(), "unexpected retained/cold export")
        dm_obj = output / "drivers/md/dm.o"
        require(dm_obj.is_file(), "missing built-in DM object")
        state["actual_dm_export_relocations"] = elf_export_records(dm_obj)
        require(set(state["actual_dm_export_relocations"]) == CORE, "actual DM export relocation census")
        for label, path in (("dm", dm_obj), ("page-io", output / "mm/page_io.o"), ("zswap", output / "mm/zswap.o"),
                            ("controller", output / GLUE / "native-observation-controller.o")):
            require(path.is_file(), "missing real link prerequisite " + label)
            state["objects"][label] = {"image": helper.image(path),
                "layouts": layouts(path, {"swapz_mm_trial_scope", "swapz_ordinary_origin"})}
            step(label + "-symbols", ["nm", str(path)])
            step(label + "-relocations", ["readelf", "-Wr", str(path)])
        for label, symbol, path in (
            ("zswap", "swapz_mm_trial_scope_publish", output / "mm/zswap.o"),
            ("controller", "swapz_trial_controller_begin_registered", output / GLUE / "native-observation-controller.o"),
        ):
            step(label + "-admission", ["objdump", "-dr", "--disassemble=" + symbol, str(path)])
            require(re.search(r"\$0x(?:fffffff3|fffffffffffffff3),\s*%[er]ax",
                              (evidence / (label + "-admission.log")).read_text()), "negative EACCES " + label)
        state["eacces"] = "PASS_BOTH_ACTUAL"
        require(sha(output / ".config") == effective_config_sha, "kernel config changed")
        require(shutil.disk_usage(scratch).free >= 512 * 1024**2, "insufficient remaining module build disk")
        # Same output, compiler, flags and real kernel-generated Module.symvers.
        external = make + ["M=" + str(module)]
        step("external-module-link-modpost", external + ["-j" + str(jobs), "W=1", "modules"], timeout=900)
        ko = module / "dm-swapz.ko"
        composite = module / "dm-swapz.o"
        target_obj = module / "dm-target.o"
        require(all(path.is_file() for path in (ko, composite, target_obj)), "missing actual module ELF")
        state["module_link"] = "PASS"
        state["modpost"] = "PASS"
        for label, path in (("module", ko), ("composite", composite), ("target", target_obj)):
            state["objects"][label] = {"image": helper.image(path)}
            step(label + "-symbols", ["nm", str(path)])
            step(label + "-relocations", ["readelf", "-Wr", str(path)])
            step(label + "-elf-header", ["readelf", "-h", str(path)])
        state["objects"]["target"]["layouts"] = layouts(target_obj, {"swapz_mm_trial_scope", "swapz_ordinary_origin"})
        target_symbols = (evidence / "target-symbols.log").read_text()
        target_relocs = (evidence / "target-relocations.log").read_text()
        require(CORE <= prior.undefined(target_symbols) and
                all(prior.relocation_present(target_relocs, name) for name in CORE), "target external relocation seam")
        module_symbols = (evidence / "module-symbols.log").read_text()
        imports = prior.undefined(module_symbols)
        state["module_imports"] = {name: exports.get(name) for name in sorted(imports)}
        state["unresolved_module_imports"] = sorted(imports - exports.keys())
        require(not state["unresolved_module_imports"], "unresolved actual module imports")
        kernel_definitions = {line.split()[-1] for line in (evidence / "kernel-symbols.log").read_text().splitlines()
                              if len(line.split()) >= 3 and line.split()[-2] != "U"}
        require(imports <= kernel_definitions, "module imports lack actual linked kernel definitions")
        state["actual_kernel_definition_count"] = len(imports)
        require(all(exports[name]["owner"] == "vmlinux" for name in imports),
                "module imports require unretained prerequisite modules")
        require(CORE <= imports, "module lost original core imports")
        # No internal module dependency may masquerade as a kernel import.
        private_target = {name for name in prior.undefined(target_symbols) if name.startswith(("swapz_", "dm_swapz_"))}
        composite_symbols = (evidence / "composite-symbols.log").read_text()
        state["target_private_ownership"] = {
            name: ("kernel_export" if name in imports else "internal_composite")
            for name in sorted(private_target)}
        for name, ownership in state["target_private_ownership"].items():
            if ownership == "internal_composite":
                require(any(prior.definition_present(composite_symbols, name, kind) for kind in ("T", "t", "D", "d", "B", "b", "R", "r", "W")),
                        "missing actual internal composite owner " + name)
        step("module-modinfo", ["modinfo", str(ko)])
        step("module-vermagic", ["modinfo", "-F", "vermagic", str(ko)])
        step("module-license", ["modinfo", "-F", "license", str(ko)])
        require((evidence / "module-vermagic.log").read_text().split()[0] == release, "module kernel release mismatch")
        require((evidence / "module-license.log").read_text().strip() == "GPL", "module GPL license mismatch")
        state["vermagic"] = (evidence / "module-vermagic.log").read_text().strip()
        step("module-source-anchor", ["modinfo", "-F", "swapz_build_source_sha", str(ko)])
        step("module-source-clean", ["modinfo", "-F", "swapz_build_source_clean", str(ko)])
        require((evidence / "module-source-anchor.log").read_text().strip() == R127_SOURCE and
                (evidence / "module-source-clean.log").read_text().strip() == "0",
                "staged module provenance metadata")
        for name, expected_size in (("swapz_mm_trial_scope", 88), ("swapz_ordinary_origin", 72)):
            census = {label: obj["layouts"][name] for label, obj in state["objects"].items()
                      if name in obj.get("layouts", {})}
            require(len(census) >= 2 and all(x["size"] == expected_size for x in census.values()) and
                    len({json.dumps(x, sort_keys=True) for x in census.values()}) == 1, "actual linked ABI " + name)
            state[name + "_layouts"] = census
        for name, metadata in state["linux_stage"].items():
            pin(linux / name, metadata["blob"])
        for name, metadata in state["module_stage"].items():
            pin(module / name, metadata["blob"])
        require(sha(output / ".config") == effective_config_sha and helper.image(symvers) == state["kernel_images"]["Module.symvers"],
                "kernel identity drift during module build")
        for label, path in (("dm-swapz.ko", ko), ("dm-swapz.o", composite),
                            ("dm-target.o", target_obj), ("dm.o", dm_obj)):
            shutil.copyfile(path, evidence / label)
        require(helper.image(bzimage) == state["kernel_images"]["bzImage"] and
                helper.image(vmlinux) == state["kernel_images"]["vmlinux"], "boot/kernel image drift")
        state["status"] = "PASS_EXPANDED_CONFIG_BZIMAGE_LINK_MODPOST_ONLY_NO_RUNTIME"
        return 0
    except Exception as error:
        failure("verifier", str(error).splitlines()[0], state.get("child_exit"))
        print("R128_FIRST_ERROR " + str(state["first_error"]), flush=True)
        return 1
    finally:
        (evidence / "results.json").write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--preflight":
        paths = tuple(Path(x).resolve() for x in sys.argv[2:])
        require(len(paths) == 13, "preflight argument census")
        preflight(dict(zip(CHECKOUTS, paths[:7])), *paths[7:10])
        verify_r125(paths[10], paths[8] / "r121-evidence/effective.config")
        verify_r126(paths[11], paths[8] / "r121-evidence/effective.config")
        verify_r127(paths[12], paths[8] / "r121-evidence/effective.config")
    elif len(sys.argv) == 2 and sys.argv[1] == "--self-test":
        pin_selftest()
        ast.parse(Path(__file__).read_bytes())
        before = {name: value for name, value in RETAIN_OPTIONS.items()}
        after = dict(before, **{name: "y" for name in VM_OPTIONS})
        require(check_config(before, after), "expanded configuration control")
        for name in (*VM_OPTIONS, *RETAIN_OPTIONS):
            broken = dict(after)
            broken[name] = "n" if after[name] == "y" else "y"
            try:
                check_config(before, broken)
            except RuntimeError:
                continue
            raise RuntimeError("config negative control accepted " + name)
        print("R128_CONFIG_CONTROLS required/retained symbols fail closed", flush=True)
    else:
        raise SystemExit(main())
