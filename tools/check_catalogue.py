"""Compare the golden components of this repository with the ones of redberry-webkit-j, the reference.

Usage: python tools/check_catalogue.py [path of the redberry-webkit-j repository]
Exit code: 0 aligned, 1 missing, extra or different files, 2 a golden folder does not exist.
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_LOCAL = _ROOT / "tests" / "ui" / "golden" / "components"
_REFERENCE = Path("ui", "src", "test", "resources", "golden", "components")
_IGNORED = frozenset({"preview.html"})


def _goldens(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file() and p.name not in _IGNORED}


def main(args: list[str]) -> int:
    """Print the differences and return the exit code."""
    repository = Path(args[0]) if args else _ROOT.parent / "redberry-webkit-j"
    reference = repository / _REFERENCE
    for folder in (_LOCAL, reference):
        if not folder.is_dir():
            print(f"folder not found: {folder}", file=sys.stderr)
            return 2
    ours, theirs = _goldens(_LOCAL), _goldens(reference)
    differences = {
        "missing": sorted(theirs.keys() - ours.keys()),
        "extra": sorted(ours.keys() - theirs.keys()),
        "different": sorted(name for name in ours.keys() & theirs.keys() if ours[name] != theirs[name]),
    }
    for kind, names in differences.items():
        for name in names:
            print(f"{kind}: {name}")
    if any(differences.values()):
        return 1
    print(f"{len(ours)} golden files aligned")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
