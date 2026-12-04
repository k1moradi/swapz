#!/usr/bin/env python3
"""Exact guarded GPL export repair for the R156 private native stage."""
import hashlib
import json
from pathlib import Path
import sys

path = Path(sys.argv[1])
before = path.read_bytes()
assert hashlib.sha256(before).hexdigest() == "2406ffcab31783bbb2801416fa8fa443e950df3df574cf9649bacff05c38a35d"
anchor = b"\treturn valid;\n}\n\n#ifdef SWAPZ_ROUND152_ORDINARY_LOWER_TEST\nstatic bool dm_swapz_ordinary_map_note_receipt"
assert before.count(anchor) == 1
after = before.replace(anchor, b"\treturn valid;\n}\nEXPORT_SYMBOL_GPL(dm_swapz_ordinary_origin_snapshot);\n\n#ifdef SWAPZ_ROUND152_ORDINARY_LOWER_TEST\nstatic bool dm_swapz_ordinary_map_note_receipt")
assert hashlib.sha256(after).hexdigest() == "e75ef478e56941f71499e3bd096ac2d2568de00d43baba32c54cdf986729e26f"
path.write_bytes(after)
print(json.dumps({"scope": "guarded existing snapshot export only; no admission", "before": hashlib.sha256(before).hexdigest(), "after": hashlib.sha256(after).hexdigest()}))
