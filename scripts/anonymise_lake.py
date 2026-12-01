"""Copy a JSONL lake, anonymising personal data in every record.

Usage: python scripts/anonymise_lake.py SRC DST
"""

import argparse
import json
import re
import shutil
import sys
from collections.abc import Iterable
from pathlib import Path

from stripe_scd.anonymise import account_fragments, anonymise_record

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


_ACCOUNT_RE = re.compile(r"acct_[A-Za-z0-9]+")


def _leaks(text: str, fragments: tuple[str, ...] = ()) -> bool:
    if "pay.stripe.com" in text or any(f in text for f in fragments):
        return True
    if any(m.group(0) != "acct_EXAMPLE" for m in _ACCOUNT_RE.finditer(text)):
        return True
    return any(
        not m.group(0).lower().endswith("@example.com")
        for m in _EMAIL_RE.finditer(text)
    )


def leaked_files(dst: Path, fragments: Iterable[str] = ()) -> list[Path]:
    """Output files still holding personal data or Stripe account details.

    Flags email-like strings outside @example.com, any account id other than
    ``acct_EXAMPLE``, any ``pay.stripe.com`` URL and any of the real account id
    ``fragments`` (the part of the account id embedded in object ids).
    """
    frags = tuple(fragments)
    bad = []
    for path in sorted(dst.rglob("*")):
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            if _leaks(text, frags):
                bad.append(path)
    return bad


def learn_fragments(src: Path) -> set[str]:
    """Account id fragments found in the ``acct_...`` values of the source lake."""
    found: set[str] = set()
    for path in sorted(src.rglob("*.jsonl")):
        with path.open(encoding="utf-8") as fin:
            for line in fin:
                if "acct_" in line:
                    found |= account_fragments(json.loads(line))
    return found


def anonymise_lake(src: Path, dst: Path, fragments: Iterable[str] = ()) -> int:
    """Rewrite every ``entity=*`` partition and marker from ``src`` into ``dst``."""
    frags = tuple(sorted(set(fragments)))
    rows = 0
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if not path.is_file() or rel.parts[0] == ".tmp":
            continue
        out = dst / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".jsonl":
            with (
                path.open(encoding="utf-8") as fin,
                out.open("w", encoding="utf-8") as fout,
            ):
                for line in fin:
                    if line.strip():
                        fout.write(
                            json.dumps(anonymise_record(json.loads(line), frags)) + "\n"
                        )
                        rows += 1
        else:
            shutil.copyfile(path, out)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path)
    parser.add_argument("dst", type=Path)
    parser.add_argument(
        "--account-fragment",
        action="append",
        default=[],
        metavar="TEXT",
        help="10-character account id fragment embedded in object ids "
        "(repeatable; also learned from acct_... values in the source)",
    )
    args = parser.parse_args(argv)
    if not args.src.is_dir():
        parser.error(f"source lake not found: {args.src}")
    if args.dst.exists() and any(args.dst.iterdir()):
        parser.error(f"destination is not empty: {args.dst}")
    fragments = learn_fragments(args.src) | set(args.account_fragment)
    print(f"anonymised {anonymise_lake(args.src, args.dst, fragments)} records")
    leaks = leaked_files(args.dst, fragments)
    if leaks:
        for path in leaks:
            print(
                f"error: leaked personal or account data remains in {path}",
                file=sys.stderr,
            )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
