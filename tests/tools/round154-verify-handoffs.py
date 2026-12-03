#!/usr/bin/env python3
"""Verify frozen R154 worker archives using the existing bounded verifier."""
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "archive_verifier", ROOT / "tests/tools/round153-verify-handoffs.py")
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)
verifier.HANDOFF = ROOT / "docs/handoff/zswapz/round154"


def main():
    verifier.require(len(sys.argv) == 2, "usage: verify NEW_DIRECTORY")
    output = Path(sys.argv[1]).absolute()
    verifier.require(output != ROOT and ROOT not in output.parents,
                     "recovery must be outside source checkout")
    output.mkdir(mode=0o700)
    entries = json.loads((verifier.HANDOFF / "agent1-handoff-index.json").read_text())["agents"]
    verifier.require([entry["agent"] for entry in entries] == [2, 3, 4],
                     "unexpected R154 agent census")
    receipts = [verifier.recover(entry, output) for entry in entries]
    verifier.require(all(not row["unlisted_files"] for row in receipts),
                     "incomplete internal manifest coverage")
    (output / "recovery.json").write_text(json.dumps(receipts, indent=2) + "\n")
    print(json.dumps(receipts, indent=2))
    for path in sorted(output.rglob("*")):
        if path.is_file() and ("patch" in path.name or path.name in
                              ("commands.txt", "source-identities.json", "report.md")):
            print("RECOVERED", path.relative_to(output))


if __name__ == "__main__":
    main()
