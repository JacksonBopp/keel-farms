"""Check tracked release files or a proposed source ZIP against local sponsor evidence.

A public name, address, or number alone has no finding. Customer-specific
records need corroborating fields from the same record. This checks the current
release, with counts and optional locations. It does not inspect Git history.
"""

import argparse
import ast
import csv
import io
import json
import re
import stat
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.access import is_local_database
from app.core.config import settings
from app.db.base import SessionLocal
from app.db.models import Account, MonthlySales, Rep, RoutePlanStop, RouteSnapshot, Visit

REPO_ROOT = Path(__file__).resolve().parents[3]
MAX_MEMBER_BYTES = 20 * 1024 * 1024
MAX_ARCHIVE_BYTES = 120 * 1024 * 1024
PRIVATE_FOLDERS = {".git", "backups", "local docs"}
DATA_SUFFIXES = {".xls", ".xlsx", ".xlsm", ".ods", ".sqlite", ".sqlite3", ".db", ".dump", ".pgdump", ".backup", ".bak", ".sql"}
ARCHIVE_SUFFIXES = {".zip", ".gz", ".bz2", ".xz", ".tar", ".7z"}
KEY_SUFFIXES = {".key", ".pem", ".p12", ".pfx"}
PUBLIC_MEDIA_SUFFIXES = {".webp", ".png", ".jpg", ".jpeg", ".svg", ".woff", ".woff2", ".ico"}
SYNTHETIC_NAMES = {"unknown", "sample", "samples", "unassigned"}
WORD = re.compile(r"[^a-z0-9]+")
NUMBER = re.compile(r"(?<![\w.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\w.])")
DATE = re.compile(r"\b\d{4}-\d{2}(?:-\d{2})?\b")
ACCOUNT_CODE = re.compile(r"(?i)\b(?:cust(?:omer)?[ _]?code|mobisoft_code)\b")
REP_CODE = re.compile(r"(?i)\b(?:agent[ _]?code|activeagent)\b")
KEY_SIGNATURE = re.compile(
    r"(?:-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|"
    r"(?<![\w-])(?:gh[pousr]_\w{24,}|github_pat_\w{45,}|"
    r"AKIA[A-Z0-9]{16}|AIza[\w-]{33,}|xox[baprs]-[\w-]{18,}|"
    r"sk_(?:live|test)_[\w-]{20,}|sk-(?:proj-|svcacct-)?[\w-]{24,}|rnd_[\w-]{20,})(?![\w-]))"
)
CREDENTIAL_URL = re.compile(
    r"(?i)\b(?:postgres(?:ql)?(?:\+psycopg)?|mysql|redis|amqps?|https?)://[^\s/\"'`<>]+"
)
NAMED_SECRET = re.compile(
    r"""(?i)\b(?:[\w-]*?(?:password|api[_-]?key|client[_-]?secret|access[_-]?token|secret[_-]?key))["']?\s*[:=]\s*"""
    r"""(["']?)([^\s\"'`,}\]]+)\1"""
)
PLACEHOLDER = re.compile(
    r"(?i)^(?:\$|<|\{|\*|\.{2,}|your(?:[_-]|$)|example(?:[_-]|$)|test(?:[_-]|$)|"
    r"sample(?:[_-]|$)|dummy(?:[_-]|$)|synthetic(?:[_-]|$)|fake(?:[_-]|$)|placeholder(?:[_-]|$)|"
    r"replace(?:[_-]|$)|none$|null$|changeme$|password$|secret$|settings\.|os\.|str$|field\b)"
)


@dataclass(frozen=True)
class Evidence:
    category: str
    facts: tuple[str, ...] = ()
    number: Decimal | None = None
    metrics: frozenset[Decimal] = frozenset()


@dataclass(frozen=True, order=True)
class Finding:
    file: str
    line: int
    kind: str


def normalize(value: str) -> str:
    return WORD.sub(" ", value.lower().replace("'", "")).strip()


def number(value: str | float) -> Decimal:
    return Decimal(str(value).replace(",", "")).quantize(Decimal("0.01"))


def usable_name(value: str | None) -> str:
    name = normalize(value or "")
    if name in SYNTHETIC_NAMES or name.startswith(("agent ", "former rep")):
        return ""
    return name


def load_evidence(db: Session) -> dict[str, set[Evidence]]:
    """Read the private reference database. Each comparison uses corroborating fields."""
    evidence: dict[str, set[Evidence]] = defaultdict(set)
    aliases: dict[int, set[str]] = {}
    for id_, name, quickbooks, code in db.execute(select(Account.id, Account.name, Account.quickbooks_name, Account.mobisoft_code)):
        names = {usable_name(v) for v in (name, quickbooks)} - {""}
        aliases[id_] = names
        if code:
            for alias in names:
                evidence[alias].add(Evidence("private customer code", (code,)))

    def add(account_id: int | None, fact: Evidence, alternate: str | None = None) -> None:
        names = aliases.get(account_id, set()) | {usable_name(alternate)}
        for name in names - {""}:
            evidence[name].add(fact)

    for rep, code in db.execute(select(Rep.name, Rep.agent_code)):
        if usable_name(rep) and code:
            evidence[usable_name(rep)].add(Evidence("private representative code", (code,)))
    for account_id, amount, sales_visits, visits, per_visit, frequency, rate, note in db.execute(select(
        RouteSnapshot.account_id, RouteSnapshot.total_sales, RouteSnapshot.sales_visits, RouteSnapshot.total_visits,
        RouteSnapshot.sales_per_visit, RouteSnapshot.sales_frequency_per_month, RouteSnapshot.sale_percent_per_visit,
        RouteSnapshot.notes,
    )):
        metrics = frozenset(number(value) for value in (sales_visits, visits, per_visit, frequency, rate, rate * 100) if value)
        if amount and len(metrics) >= 2:
            add(account_id, Evidence("customer route-sheet figures", number=number(amount), metrics=metrics - {number(amount)}))
        if note and len(normalize(note).split()) >= 4:
            add(account_id, Evidence("private account note", (normalize(note),)))
    for account_id, day, amount in db.execute(select(Visit.account_id, Visit.visit_date, Visit.sale_amount).where(Visit.sale_amount != 0)):
        add(account_id, Evidence("customer visit sale", (day.isoformat(),), number(amount)))
    for account_id, name, year, month, amount in db.execute(select(
        MonthlySales.account_id, MonthlySales.customer_name, MonthlySales.year, MonthlySales.month, MonthlySales.amount,
    ).where(MonthlySales.amount != 0)):
        add(account_id, Evidence("customer monthly sale", (f"{year:04d}-{month:02d}",), number(amount)), name)
    for account_id, day, rep in db.execute(select(
        RoutePlanStop.account_id, RoutePlanStop.day_date, Rep.name,
    ).join(Rep, RoutePlanStop.rep_id == Rep.id).where(RoutePlanStop.day_date.is_not(None), RoutePlanStop.removed.is_(False))):
        if usable_name(rep):
            add(account_id, Evidence("private scheduled stop", (day.isoformat(), usable_name(rep))))
    return dict(evidence)


def secret_present(value: str) -> bool:
    if KEY_SIGNATURE.search(value):
        return True
    for match in CREDENTIAL_URL.finditer(value):
        u = urlsplit(match[0])
        if not u.password:
            continue
        if u.hostname in {"localhost", "127.0.0.1", "::1", "db"} and u.username == u.password == "keelfarms":  # pragma: allowlist secret
            continue
        if u.hostname in {"host", "example.com", "your-host"} and (u.password == "pass" or PLACEHOLDER.match(u.password)):  # pragma: allowlist secret
            continue
        return True
    return any(
        len(match[2]) >= 12 and not PLACEHOLDER.match(match[2])
        and any(ch.isdigit() or not (ch.isalpha() or ch == "_") for ch in match[2])
        for match in NAMED_SECRET.finditer(value)
    )


def contains_words(haystack: str, needle: str) -> bool:
    return f" {needle} " in f" {haystack} "


def kinds_in_record(record: str, evidence: set[Evidence]) -> set[str]:
    observed: set[Decimal] = set()
    for match in NUMBER.finditer(DATE.sub(" ", record)):
        try:
            observed.add(number(match[0].rstrip(",")))
        except InvalidOperation:
            continue
    normalized = normalize(record)
    findings = set()
    for fact in evidence:
        if fact.category in {"private customer code", "private representative code"}:
            marker = ACCOUNT_CODE if fact.category == "private customer code" else REP_CODE
            if marker.search(record) and contains_words(normalized, normalize(fact.facts[0])):
                findings.add(fact.category)
        elif fact.category == "private account note":
            if contains_words(normalized, fact.facts[0]):
                findings.add(fact.category)
        elif fact.category == "private scheduled stop":
            day, rep = fact.facts
            if day in record and contains_words(normalized, rep):
                findings.add(fact.category)
        elif fact.number in observed:
            if fact.category == "customer route-sheet figures":
                if len(observed & fact.metrics) >= 2:
                    findings.add(fact.category)
            elif fact.facts[0] in record and re.search(r"(?i)\b(?:sale|sales|amount|revenue|invoice|sale_amount)\b", record):
                findings.add(fact.category)
    return findings


def records(path: str, body: str) -> Iterator[tuple[int, str]]:
    yield from enumerate(body.splitlines(), 1)
    if path.endswith((".csv", ".tsv")):
        try:
            delimiter = "\t" if path.endswith(".tsv") else ","
            rows = csv.DictReader(io.StringIO(body), delimiter=delimiter, strict=True)
            for row in rows:
                yield rows.line_num, " ".join(f"{k} {v}" for k, v in row.items() if k)
        except csv.Error:
            return
    if path.endswith(".json"):
        try:
            values = json.loads(body)
        except ValueError:
            return
        queue = [values]
        while queue:
            entry = queue.pop()
            if isinstance(entry, dict):
                yield 1, " ".join(f"{k} {v}" for k, v in entry.items() if isinstance(v, (str, int, float)))
                queue.extend(v for v in entry.values() if isinstance(v, (dict, list)))
            elif isinstance(entry, list):
                queue.extend(v for v in entry if isinstance(v, (dict, list)))
    if path.endswith(".py"):
        try:
            syntax = ast.parse(body)
        except (SyntaxError, ValueError):
            return
        for entry in ast.walk(syntax):
            if isinstance(entry, (ast.Dict, ast.List, ast.Tuple)) and entry.lineno < entry.end_lineno:
                try:
                    literal = ast.literal_eval(entry)
                except (ValueError, TypeError, RecursionError):
                    continue
                if isinstance(literal, dict):
                    yield entry.lineno, " ".join(f"{k} {v}" for k, v in literal.items() if isinstance(v, (str, int, float)))
                elif all(isinstance(v, (str, int, float)) for v in literal):
                    yield entry.lineno, " ".join(map(str, literal))


def file_kind(path: PurePosixPath, data: bytes) -> str | None:
    suffix = path.suffix.lower()
    name = path.name.lower()
    folders = tuple(folder.lower() for folder in path.parts[:-1])
    if PRIVATE_FOLDERS.intersection(folders) or ("data", "raw") in pairwise(folders):
        return "private working file"
    if name.startswith(".env") and name != ".env.example":
        return "environment file"
    if data.startswith((b"PGDMP", b"SQLite format 3", b"\xd0\xcf\x11\xe0")) or suffix in DATA_SUFFIXES:
        return "private export or database artifact"
    if data.startswith((b"PK\x03\x04", b"\x1f\x8b")) or suffix in ARCHIVE_SUFFIXES:
        return "nested archive"
    if suffix in KEY_SUFFIXES:
        return "key material"
    return None


def check_files(files: Iterable[tuple[str, bytes]], evidence: dict[str, set[Evidence]]) -> set[Finding]:
    leaves = defaultdict(set)
    for name in evidence:
        leaves[name.split()[0]].add(name)
    hits = set()
    for index, (filename, data) in enumerate(files, 1):
        path = PurePosixPath(filename)
        private_name = any(contains_words(normalize(filename), v) for v in evidence) or secret_present(filename)
        label = f"[redacted path {index}]" if private_name else filename
        kind = file_kind(path, data)
        if kind:
            hits.add(Finding(label, 1, kind))
            continue
        if len(data) > MAX_MEMBER_BYTES:
            hits.add(Finding(label, 1, "oversized release file"))
            continue
        try:
            body = data.decode("utf-8-sig")
            if "\x00" in body:
                raise ValueError
        except (UnicodeDecodeError, ValueError):
            if path.suffix.lower() not in PUBLIC_MEDIA_SUFFIXES:
                hits.add(Finding(label, 1, "unreviewed binary file"))
            continue
        for lineno, record in records(filename, body):
            if secret_present(record):
                hits.add(Finding(label, lineno, "credential material"))
            normalized = normalize(record)
            words = normalized.split()
            lookup = set().union(*(leaves[w] for w in set(words) if w in leaves))
            facts = set().union(*(evidence[name] for name in lookup if contains_words(normalized, name)))
            if facts:
                hits.update(Finding(label, lineno, kind) for kind in kinds_in_record(record, facts))
    return hits


def tracked_files(root: Path) -> Iterator[tuple[str, bytes]]:
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=root)
    for entry in tracked.rstrip(b"\0").split(b"\0"):
        if not entry:
            continue
        name = entry.decode()
        path = root / name
        if path.is_symlink():
            raise ValueError("source symlink requires review")
        yield name, path.read_bytes()


def archive_files(path: Path) -> Iterator[tuple[str, bytes]]:
    with ZipFile(path) as archive:
        entries = archive.infolist()
        names = {entry.filename for entry in entries}
        if len(names) != len(entries) or sum(entry.file_size for entry in entries) > MAX_ARCHIVE_BYTES:
            raise ValueError("archive size or duplicate member requires review")
        for member in entries:
            target = PurePosixPath(member.filename)
            if target.is_absolute() or ".." in target.parts or "\\" in member.filename or stat.S_ISLNK(member.external_attr >> 16):
                raise ValueError("unsafe archive member")
            if member.is_dir():
                continue
            if member.file_size > MAX_MEMBER_BYTES:
                raise ValueError("archive member size requires review")
            yield member.filename, archive.read(member)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--where", action="store_true", help="also list redacted locations")
    parser.add_argument("--archive", type=Path, help="check a proposed source ZIP instead of tracked files")
    args = parser.parse_args(argv)
    if not is_local_database(settings.database_url):
        print("Current-release privacy check inconclusive. Use the verified local sponsor reference database.")
        return 2
    try:
        with SessionLocal() as db:
            if db.get_bind().dialect.name == "postgresql":
                db.execute(text("SET TRANSACTION READ ONLY"))
            if db.scalar(select(RouteSnapshot.id).limit(1)) is None and db.scalar(select(MonthlySales.id).limit(1)) is None:
                print("Current-release privacy check inconclusive. No financial reference records were available.")
                return 2
            evidence = load_evidence(db)
        files = archive_files(args.archive) if args.archive else tracked_files(REPO_ROOT)
        checked = 0

        def measured_files() -> Iterator[tuple[str, bytes]]:
            nonlocal checked
            for entry in files:
                checked += 1
                yield entry

        findings = check_files(measured_files(), evidence)
    except (SQLAlchemyError, OSError, subprocess.CalledProcessError, ValueError, BadZipFile, InvalidOperation):
        print("Current-release privacy check inconclusive. The reference database or release files could not be checked.")
        return 2
    if checked == 0 or not evidence:
        print("Current-release privacy check inconclusive. No files or reference evidence were available.")
        return 2
    print(f"Checked {checked} release files using {len(evidence)} local contextual references.")
    if findings:
        counts = Counter(finding.kind for finding in findings)
        print(f"Found {len(findings)} locations: " + ", ".join(f"{n} {kind}" for kind, n in sorted(counts.items())))
        if args.where:
            for finding in sorted(findings):
                print(f"  {finding.file}:{finding.line} ({finding.kind})")
        return 1
    print("No confidential sponsor data or credential material detected in the checked release files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
