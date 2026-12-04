"""Specification 1.2.1 -- matching the same customer across systems. Cases
follow the real kinds of spelling differences between Mobisoft and
QuickBooks; the names are invented (S-N1.1).
"""

from app.services.account_matching import NameIndex, match_key, store_key


def test_match_key_ignores_apostrophes_ampersands_and_leading_zeros():
    assert match_key("O'Keefe's") == match_key("OKeefes")
    assert match_key("Paws & Pints") == match_key("Paws  Pints")
    assert match_key("Publix #0386") == match_key("Publix #386")


def test_exact_match_tolerates_an_apostrophe_turned_into_a_space():
    index = NameIndex.from_names(["Fish O'Grady's Port Harbor"])

    match = index.match("Fish O Gradys Port Harbor")

    assert (match.name, match.method) == ("Fish O'Grady's Port Harbor", "exact")


def test_store_key_keeps_words_that_distinguish_separate_accounts():
    assert store_key("Publix #0386 Harbor Crossing") == store_key("Publix #0386")
    assert store_key("Walmart Liquor #3911 Lakeland") != store_key("Walmart #3911 Lakeland")
    assert store_key("Walmart #0629") != store_key("Walmart Liquor #0629A")
    assert store_key("Anchors Tap") is None


def test_exact_match_after_normalization():
    index = NameIndex.from_names(["O'Keefe's Bar & Grille"])

    match = index.match("OKeefes Bar  Grille")

    assert (match.name, match.method) == ("O'Keefe's Bar & Grille", "exact")


def test_store_number_match_ignores_the_location_suffix():
    index = NameIndex.from_names(["Publix #0386 Harbor Crossing", "Publix #0518 Bay Market Square"])

    match = index.match("Publix #0386")

    assert (match.name, match.method) == ("Publix #0386 Harbor Crossing", "store_number")


def test_fuzzy_match_catches_small_spelling_differences():
    index = NameIndex.from_names(["Olde Harbour Cafe", "Anchors Tap"])

    match = index.match("Old Harbour Cafe")

    assert (match.name, match.method) == ("Olde Harbour Cafe", "fuzzy")


def test_fuzzy_match_never_crosses_store_numbers():
    index = NameIndex.from_names(["Publix #4418 Somewhere"])

    match = index.match("Publix #4417")

    assert match.name is None


def test_shared_alias_is_ambiguous_rather_than_guessed():
    # QuickBooks lists several stores whose company name is just "7-Eleven".
    index = NameIndex(
        [
            ("7-Eleven Maple Ave", "7-Eleven Maple Ave"),
            ("7-Eleven", "7-Eleven Maple Ave"),
            ("7-Eleven Cedar Lane Drive", "7-Eleven Cedar Lane Drive"),
            ("7-Eleven", "7-Eleven Cedar Lane Drive"),
        ]
    )

    match = index.match("7-Eleven")

    assert match.name is None
    assert match.method == "ambiguous"
    assert {match.candidate, match.runner_up} == {"7-Eleven Maple Ave", "7-Eleven Cedar Lane Drive"}


def test_company_name_alias_finds_the_full_customer_record():
    index = NameIndex([("Circle K #0279 Lakeland", "Circle K #0279 Lakeland"), ("Circle K #0279", "Circle K #0279 Lakeland")])

    assert index.match("Circle K #0279").name == "Circle K #0279 Lakeland"


def test_no_match_when_nothing_is_close():
    index = NameIndex.from_names(["Anchors Tap"])

    match = index.match("Datz")

    assert (match.name, match.method) == (None, "none")


def test_chain_store_agrees_across_spellings():
    from app.services.account_matching import chain_store

    assert chain_store("Publix Super Markets Inc #0421") == ("publix", "421")
    assert chain_store("Publix #0421") == ("publix", "421")
    assert chain_store("WAL MART SUPERCENTER #3911") == chain_store("Walmart #3911")
    assert chain_store("Publix Super Markets Inc 099282") == ("publix", "99282")
    assert chain_store("Joe's Bar") is None
