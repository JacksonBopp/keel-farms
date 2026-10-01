"""Matching the same real-world customer across systems that spell it
differently (Specification 1.2.1).

Mobisoft, QuickBooks, and the sponsor's own route sheet all name the same
store slightly differently: "Beef O Bradys" vs "Beef O'Brady's", "Barks
Brews" vs "Barks & Brews", "Publix #0793" vs "Publix #0793 Plant City
Crossing". Matching runs in order of confidence:

1. exact, after normalizing punctuation, apostrophes, "&", and leading
   zeros in store numbers
2. chain + store number ("Publix #0793" ignores the location suffix)
3. fuzzy text similarity, only between names whose store numbers agree, so
   "Publix #1681" can never fuzzy-match "Publix #1682"

A name that points at more than one candidate (QuickBooks lists three
different stores whose company name is just "7-Eleven") is reported as
ambiguous instead of guessed, and lands in a review file for a person to
resolve (Specification 1.2.2).
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher

FUZZY_MATCH_THRESHOLD = 0.88
AMBIGUITY_MARGIN = 0.02

_APOSTROPHES_RE = re.compile(r"['’`&]")
_PUNCTUATION_RE = re.compile(r"[^\w\s]")
_LEADING_ZEROS_RE = re.compile(r"\b0+(\d)")
_WHITESPACE_RE = re.compile(r"\s+")
_NUMBER_RE = re.compile(r"\d+[a-z]?")
_STORE_RE = re.compile(r"^(.*?)#\s*0*(\d+[a-z]?)\b")


def match_key(name: str) -> str:
    key = _APOSTROPHES_RE.sub("", (name or "").lower())
    key = _PUNCTUATION_RE.sub(" ", key)
    key = _LEADING_ZEROS_RE.sub(r"\1", key)
    return _WHITESPACE_RE.sub(" ", key).strip()


def _exact_key(key: str) -> str:
    # Mobisoft sometimes turns an apostrophe into a space ("Beef O Bradys")
    # and sometimes drops it ("OMaddys"), so exact lookups ignore spacing.
    return key.replace(" ", "")


def store_key(name: str) -> str | None:
    """"Walmart Liquor #0547A Plant City" -> "walmart liquor#547a". Keeps
    every word before the number, so Walmart #1245 and Walmart Liquor
    #1245 (two different accounts) stay distinct.
    """
    found = _STORE_RE.match((name or "").lower())
    if not found:
        return None
    return f"{match_key(found.group(1))}#{found.group(2)}"


# Chains whose stores are told apart by number. Keys are matched against
# the start of a name with spaces/punctuation removed, so "Wal-Mart
# Supercenter #1245", "WAL MART #1245" and "Walmart #1245" agree.
CHAINS: dict[str, str] = {
    "publix": "Publix",
    "walmart": "Walmart",
    "winndixie": "Winn-Dixie",
    "totalwine": "Total Wine",
    "abcfine": "ABC Fine Wine & Spirits",
    "aldi": "Aldi",
    "savealot": "Save A Lot",
    "sams": "Sam's Club",
    "target": "Target",
    "costco": "Costco",
    "bjs": "BJ's",
    "traderjoe": "Trader Joe's",
    "sprouts": "Sprouts",
    "wholefoods": "Whole Foods",
    "thefreshmarket": "The Fresh Market",
    "firstwatch": "First Watch",
    "longhorn": "LongHorn Steakhouse",
    "olivegarden": "Olive Garden",
    "carrabba": "Carrabba's",
    "bobevans": "Bob Evans",
    "redlobster": "Red Lobster",
    "outback": "Outback",
    "bahamabreeze": "Bahama Breeze",
    "cheddar": "Cheddar's",
    "denny": "Denny's",
    "chili": "Chili's",
    "applebee": "Applebee's",
    "texasroadhouse": "Texas Roadhouse",
    "bonefish": "Bonefish Grill",
    "crackerbarrel": "Cracker Barrel",
    "buffalowild": "Buffalo Wild Wings",
    "amc": "AMC Theatres",
}
_CHAIN_NUMBER_RE = re.compile(r"#\s*0*(\d+[a-z]?)|\b0*(\d{2,5}[a-z]?)\b")


def chain_of(name: str) -> str | None:
    """'WAL MART SUPERCENTER #1245' -> 'walmart'; None if not a known chain."""
    squashed = _exact_key(match_key(name))
    return next((key for key in CHAINS if squashed.startswith(key)), None)


def chain_store(name: str) -> tuple[str, str] | None:
    """('publix', '834') for 'Publix Super Markets Inc #0834' and 'Publix
    #0834' alike -- the same store whichever system spelled it."""
    chain = chain_of(name)
    found = _CHAIN_NUMBER_RE.search((name or "").lower())
    if not chain or not found:
        return None
    return chain, found.group(1) or found.group(2)


def _numbers(key: str) -> set[str]:
    return set(_NUMBER_RE.findall(key))


@dataclass(frozen=True)
class NameMatch:
    name: str | None  # the accepted match, or None
    method: str  # "exact" | "store_number" | "fuzzy" | "ambiguous" | "none"
    score: float
    candidate: str | None = None  # best candidate even when not accepted, for review
    runner_up: str | None = None


class NameIndex:
    """Candidate names from one system, queried with names from another.

    Built from (alias, canonical) pairs so one record can be found under
    several spellings -- e.g. a QuickBooks customer's display name and its
    company name. An alias shared by different records is never matched
    automatically.
    """

    def __init__(self, pairs):
        self._by_key: dict[str, set[str]] = defaultdict(set)
        self._by_exact: dict[str, set[str]] = defaultdict(set)
        self._by_store: dict[str, set[str]] = defaultdict(set)
        for alias, canonical in pairs:
            if not alias or not canonical:
                continue
            key = match_key(alias)
            self._by_key[key].add(canonical)
            self._by_exact[_exact_key(key)].add(canonical)
            skey = store_key(alias)
            if skey:
                self._by_store[skey].add(canonical)

    @classmethod
    def from_names(cls, names):
        return cls((name, name) for name in names)

    def match(self, name: str) -> NameMatch:
        key = match_key(name)
        if not key:
            return NameMatch(None, "none", 0.0)

        exact = self._by_exact.get(_exact_key(key))
        if exact:
            return self._single(exact, "exact")

        skey = store_key(name)
        if skey and skey in self._by_store:
            return self._single(self._by_store[skey], "store_number")

        numbers = _numbers(key)
        scored = []
        for candidate_key, canonicals in self._by_key.items():
            if len(canonicals) != 1 or _numbers(candidate_key) != numbers:
                continue
            scored.append((SequenceMatcher(None, key, candidate_key).ratio(), next(iter(canonicals))))
        if not scored:
            return NameMatch(None, "none", 0.0)

        scored.sort(key=lambda pair: pair[0], reverse=True)
        best_score, best = scored[0]
        runner_score, runner = scored[1] if len(scored) > 1 else (0.0, None)
        if best_score < FUZZY_MATCH_THRESHOLD:
            return NameMatch(None, "none", round(best_score, 3), candidate=best)
        if runner_score >= FUZZY_MATCH_THRESHOLD and best_score - runner_score < AMBIGUITY_MARGIN:
            return NameMatch(None, "ambiguous", round(best_score, 3), candidate=best, runner_up=runner)
        return NameMatch(best, "fuzzy", round(best_score, 3), candidate=best)

    @staticmethod
    def _single(canonicals: set[str], method: str) -> NameMatch:
        if len(canonicals) == 1:
            return NameMatch(next(iter(canonicals)), method, 1.0)
        ordered = sorted(canonicals)
        return NameMatch(None, "ambiguous", 1.0, candidate=ordered[0], runner_up=ordered[1])
