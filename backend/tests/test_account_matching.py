"""Specification 1.2.1 -- matching the same customer across systems. Cases
are taken from real spelling differences between Mobisoft and QuickBooks.
"""

from app.services.account_matching import NameIndex, match_key, store_key


def test_match_key_ignores_apostrophes_ampersands_and_leading_zeros():
    assert match_key("O'Maddy's") == match_key("OMaddys")
    assert match_key("Barks & Brews") == match_key("Barks  Brews")
    assert match_key("Publix #0793") == match_key("Publix #793")


def test_exact_match_tolerates_an_apostrophe_turned_into_a_space():
    index = NameIndex.from_names(["Beef O'Brady's New Port Richey"])

    match = index.match("Beef O Bradys New Port Richey")

    assert (match.name, match.method) == ("Beef O'Brady's New Port Richey", "exact")


def test_store_key_keeps_words_that_distinguish_separate_accounts():
    assert store_key("Publix #0793 Plant City Crossing") == store_key("Publix #0793")
    assert store_key("Walmart Liquor #1245 Lakeland") != store_key("Walmart #1245 Lakeland")
    assert store_key("Walmart #0547") != store_key("Walmart Liquor #0547A")
    assert store_key("Bottles Pub") is None


def test_exact_match_after_normalization():
    index = NameIndex.from_names(["O'Maddy's Bar & Grille"])

    match = index.match("OMaddys Bar  Grille")

    assert (match.name, match.method) == ("O'Maddy's Bar & Grille", "exact")


def test_store_number_match_ignores_the_location_suffix():
    index = NameIndex.from_names(["Publix #0793 Plant City Crossing", "Publix #0702 Town and Country Square"])

    match = index.match("Publix #0793")

    assert (match.name, match.method) == ("Publix #0793 Plant City Crossing", "store_number")


def test_fuzzy_match_catches_small_spelling_differences():
    index = NameIndex.from_names(["Olde Baye Cafe", "Bottles Pub"])

    match = index.match("Old Baye Cafe")

    assert (match.name, match.method) == ("Olde Baye Cafe", "fuzzy")


def test_fuzzy_match_never_crosses_store_numbers():
    index = NameIndex.from_names(["Publix #1682 Somewhere"])

    match = index.match("Publix #1681")

    assert match.name is None


def test_shared_alias_is_ambiguous_rather_than_guessed():
    # QuickBooks lists several stores whose company name is just "7-Eleven".
    index = NameIndex(
        [
            ("7-Eleven Boggy Creek Rd", "7-Eleven Boggy Creek Rd"),
            ("7-Eleven", "7-Eleven Boggy Creek Rd"),
            ("7-Eleven Spring Hill Drive", "7-Eleven Spring Hill Drive"),
            ("7-Eleven", "7-Eleven Spring Hill Drive"),
        ]
    )

    match = index.match("7-Eleven")

    assert match.name is None
    assert match.method == "ambiguous"
    assert {match.candidate, match.runner_up} == {"7-Eleven Boggy Creek Rd", "7-Eleven Spring Hill Drive"}


def test_company_name_alias_finds_the_full_customer_record():
    index = NameIndex([("Circle K #0279 Lakeland", "Circle K #0279 Lakeland"), ("Circle K #0279", "Circle K #0279 Lakeland")])

    assert index.match("Circle K #0279").name == "Circle K #0279 Lakeland"


def test_no_match_when_nothing_is_close():
    index = NameIndex.from_names(["Bottles Pub"])

    match = index.match("Datz")

    assert (match.name, match.method) == (None, "none")


def test_chain_store_agrees_across_spellings():
    from app.services.account_matching import chain_store

    assert chain_store("Publix Super Markets Inc #0834") == ("publix", "834")
    assert chain_store("Publix #0834") == ("publix", "834")
    assert chain_store("WAL MART SUPERCENTER #1245") == chain_store("Walmart #1245")
    assert chain_store("Publix Super Markets Inc 0879") == ("publix", "879")
    assert chain_store("Joe's Bar") is None
