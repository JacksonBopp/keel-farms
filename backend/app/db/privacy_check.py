"""Check that no real Keel Farms name or address is in the repository (S-N1.1).

Reads the real account names (Mobisoft and QuickBooks spellings), rep names
and street addresses from the local database -- the one rebuilt from the
files under data/raw/ -- plus data/raw/sponsor/known_reps.json, and searches
every file git tracks for them. Only counts and file:line locations are
printed, never the names themselves, so the output is safe to paste.

It needs the real data, so it can't run in CI: run it on a machine that has
it, before a release or a push.

Run: python -m app.db.privacy_check           (counts per kind)
     python -m app.db.privacy_check --where   (and each file:line)
Exit status 1 when anything is found.

Left out on purpose: names too short or too common to mean anything
("Unknown", "Samples"), placeholders ("Agent 0005", "Unassigned"), chain
brands on their own ("Publix", "7-Eleven" -- the matcher needs them; a store
number is what identifies a customer), and the sponsor's own brand.
"""

import argparse
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from sqlalchemy import select

from app.db.base import SessionLocal
from app.db.import_mobisoft import load_known_reps
from app.db.models import Account, Rep

REPO_ROOT = Path(__file__).resolve().parents[3]
MIN_NAME_LENGTH = 6
# Public names that aren't customer data on their own.
PUBLIC_NAMES = {
    "unknown", "samples", "sample", "cocktail", "unassigned",
    "7 eleven", "publix", "walmart", "total wine", "circle k", "winn dixie", "abc", "wawa",
    "florida berry wines", "keel farms",
}
BINARY_SUFFIXES = (".png", ".jpg", ".jpeg", ".ico", ".gif", ".gz", ".xlsx", ".xls", ".pdf", ".woff", ".woff2", ".lock", ".svg", ".db")
_NON_WORD = re.compile(r"[^a-z0-9#]+")
# "9832-1 Little Rd Suite 4" -> "9832 little": the house number and the
# first word of the street find the address however it's written.
# (Matched after normalize(), which has turned the "-1" into " 1".)
_ADDRESS_KEY = re.compile(r"^(\d{3,6})(?: \d{1,3})? (?:[nsew] )?([a-z]{2,})")


def normalize(text: str) -> str:
    return _NON_WORD.sub(" ", text.lower().replace("'", "")).strip()


def _address_key(address: str) -> str | None:
    found = _ADDRESS_KEY.match(normalize(address))
    return f"{found.group(1)} {found.group(2)}" if found else None


def real_terms(db) -> dict[str, str]:
    """Normalized term -> its kind ("account", "rep", "address")."""
    terms: dict[str, str] = {}

    def add(value: str | None, kind: str, min_length: int = MIN_NAME_LENGTH) -> None:
        term = normalize(value or "")
        if len(term) >= min_length and term not in PUBLIC_NAMES and not term.startswith(("agent ", "former rep")):
            terms.setdefault(term, kind)

    for name, quickbooks_name, street in db.execute(select(Account.name, Account.quickbooks_name, Account.street_address)):
        add(name, "account")
        add(quickbooks_name, "account")
        key = _address_key(street or "")
        if key:
            terms.setdefault(key, "address")
    for (name,) in db.execute(select(Rep.name)):
        add(name, "rep", min_length=3)
    for known in load_known_reps().values():
        add(known.name, "rep", min_length=3)
    return terms


def find(terms: dict[str, str], root: Path = REPO_ROOT) -> list[tuple[str, int, str]]:
    """(file, line, kind) for every tracked line holding a real term."""
    files = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True).stdout.split("\n")
    pattern = re.compile(r"(?<![a-z0-9])(" + "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)) + r")(?![a-z0-9])")
    hits = []
    for name in files:
        if not name or name.lower().endswith(BINARY_SUFFIXES):
            continue
        try:
            lines = (root / name).read_text(encoding="utf-8").split("\n")
        except (OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(lines, start=1):
            for found in pattern.finditer(normalize(line)):
                hits.append((name, number, terms[found.group(1)]))
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--where", action="store_true", help="also list each file:line (never the name)")
    args = parser.parse_args(argv)

    db = SessionLocal()
    try:
        terms = real_terms(db)
    finally:
        db.close()
    if not terms:
        print("No real data in this database -- nothing to check against (run it where the real data is).")
        return 0

    hits = find(terms)
    kinds = Counter(kind for _, _, kind in hits)
    print(f"Checked {len(terms)} real names and addresses against the tracked files.")
    if not hits:
        print("None found.")
        return 0
    print(f"Found {len(hits)} on {len({f for f, _, _ in hits})} file(s): " + ", ".join(f"{n} {k}" for k, n in sorted(kinds.items())))
    if args.where:
        for name, number, kind in hits:
            print(f"  {name}:{number}  ({kind})")
    return 1


if __name__ == "__main__":
    sys.exit(main())
