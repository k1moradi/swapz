"""Shared source-only check for the permanently disabled DM import boundary."""
from pathlib import Path
import re
import subprocess


GUARD = "SWAPZ_ROUND024_DM_IMPORT_KBUILD_PROBE"
OLD_MARKER = "SWAPZ_ROUND023_COMPRESSED_DM_IMPORT_DISABLED_NO_AUTHENTIC_CARRIER"
OLD_STUB = "swapz_compressed_import_disabled"
PROBE = "swapz_round024_dm_import_kbuild_probe"
HISTORICAL_COMMIT = "80a141cc591f66392bdb674a2cec48991259f581"
HISTORICAL_BLOB = "94ee1133771ffa225f14912ba260df46d258874b"
DM_PATH = "src/kernel/dm-target.c"
ADMISSION_INCLUDE = '#include "zswap-import-admission.h"'


def require(condition, label):
    if not condition:
        raise RuntimeError("source drift: " + label)


def positive_guard(condition):
    # Accept only a conjunction of positive defined() tests, never an OR,
    # negation, or fallback branch which could admit a guard-off build.
    terms = [term.strip() for term in condition.split("&&")]
    return (f"defined({GUARD})" in terms and all(
        re.fullmatch(r"defined\([A-Za-z_][A-Za-z_0-9]*\)", term)
        for term in terms))


def verify_current_boundary(dm, admission, importer):
    require(OLD_MARKER not in dm and OLD_STUB not in dm,
            "obsolete permanently disabled import absent")
    require(dm.count(ADMISSION_INCLUDE) == 1 and
            f"#if defined({GUARD})\n{ADMISSION_INCLUDE}\n" in dm and
            '"zswap-import-codec.h"' not in dm,
            "sole opt-in admission include")
    require(re.search(r"(?m)^\s*#\s*(?:define|undef)\s+" + GUARD + r"\b",
                      dm) is None, "import guard selected externally only")
    require(len(re.findall(r"\b" + PROBE + r"\b", dm)) == 1 and
            f"static __used noinline int {PROBE}(" in dm,
            "unreferenced compiler-only import probe")
    require("#define SWAPZ_ZSWAP_IMPORT_ADMISSION_ACTIVE 0U" in admission and
            "#define SWAPZ_ZSWAP_IMPORT_ACTIVE 0U" in importer,
            "disabled admission and codec gates")
    require(re.search(r"static inline int swapz_zswap_admission_try_live\(\s*"
                      r"struct swapz_zswap_admission_transaction \*transaction\)"
                      r"\s*\{\s*\(void\)transaction;\s*"
                      r"return -EOPNOTSUPP;\s*\}", admission) is not None,
            "unconditional live import refusal")

    # Every current use of the admission API or representation is behind a
    # positive compiler-only guard. Follow nested branches and line-spliced
    # directives; a changed conditional form must be reviewed, not guessed.
    guards = []
    directive = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)$")
    imported = re.compile(r"zswap-import-admission\.h|\bswapz_zswap_admission_"
                          r"|\bSWAPZ_ZSWAP_ADMISSION_|\bSWAPZ_ZSWAP_IMPORT_REPRESENTATION\b"
                          r"|\b" + PROBE + r"\b")
    for line in dm.replace("\\\n", " ").splitlines():
        match = directive.match(line)
        if match:
            kind, condition = match.groups()
            if kind in ("if", "ifdef", "ifndef"):
                guards.append(kind == "if" and positive_guard(condition))
            elif kind in ("else", "elif"):
                require(bool(guards), "unbalanced import guard branches")
                guards[-1] = kind == "elif" and positive_guard(condition)
            else:
                require(bool(guards), "unbalanced import guard end")
                guards.pop()
        elif imported.search(line):
            require(any(guards), "admission reference outside positive import guard")
    require(not guards, "unclosed import guard")


def verify_historical_stub(root: Path):
    # The full-history transaction suite checks the immutable old production
    # source independently. The current native suite also works in a shallow
    # checkout without treating an absent Git object as historical evidence.
    def git(*args):
        try:
            result = subprocess.run(["git", *args], cwd=root, capture_output=True,
                                    text=True, timeout=15, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError("historical import witness unavailable") from error
        require(result.returncode == 0, "historical import witness unavailable")
        return result.stdout

    witness = HISTORICAL_COMMIT + ":" + DM_PATH
    require(git("rev-parse", witness).strip() == HISTORICAL_BLOB,
            "historical import witness blob")
    source = git("show", witness)
    stub = (f"#if 0 /* {OLD_MARKER} */\n{ADMISSION_INCLUDE}\n"
            f"static int {OLD_STUB}(void)\n{{\n\treturn -EOPNOTSUPP;\n}}\n"
            f"#endif /* {OLD_MARKER} */")
    require(source.count(stub) == 1 and source.count(OLD_STUB) == 1,
            "historical permanently excluded import stub")
