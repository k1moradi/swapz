#!/usr/bin/env python3
"""Inventory actual native and module link domains, never stub providers."""
import json
from pathlib import Path
import subprocess
import sys


def symbols(path, flag):
    output = subprocess.check_output(["nm", "-P", flag, str(path)], text=True,
                                     timeout=90)
    return {line.split()[0] for line in output.splitlines()
            if len(line.split()) >= 2 and not line.endswith(":")}


def project(name):
    return name.startswith(("swapz_", "zswap_cooperative_", "dm_swapz_"))


def main():
    native, target, destination = map(Path, sys.argv[1:])
    native_defined = symbols(native, "--defined-only")
    target_defined = symbols(target, "--defined-only")
    native_undefined = {name for name in symbols(native, "--undefined-only") if project(name)}
    target_undefined = {name for name in symbols(target, "--undefined-only") if project(name)}
    boundary = target_undefined & native_defined
    # Export encoding varies across kernel revisions; include both actual
    # export record and symbol table entry names, never infer from definition.
    missing_exports = {name for name in boundary
                       if "__ksymtab_" + name not in native_defined
                       and "__export_symbol_" + name not in native_defined}
    result = {
        "scope": "DIRECTED_LINK_DOMAINS_NOT_VMLINUX_OR_MODPOST",
        "native_project_undefined": sorted(native_undefined),
        "target_project_undefined": sorted(target_undefined),
        "target_to_native_existing_definitions": sorted(boundary),
        "target_to_native_export_not_seen": sorted(missing_exports),
        "project_without_definition_in_either_domain": sorted(
            (native_undefined | target_undefined) - native_defined - target_defined),
        "native_to_target_dependency": sorted(native_undefined & target_defined),
    }
    destination.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
