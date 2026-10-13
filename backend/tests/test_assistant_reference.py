import re
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.services import assistant_reference, grading
from app.services.assistant_reference import REFERENCE_PATH, build_reference, render_reference
from app.services.chat import generate_summary


@pytest.fixture(autouse=True)
def _fresh_reference():
    build_reference.cache_clear()
    yield
    build_reference.cache_clear()


def test_the_shipped_reference_renders_with_nothing_left_to_fill_in():
    reference = build_reference()

    assert "{{" not in reference
    assert "<!--" not in reference
    assert reference.startswith("# Keel Farms dashboard reference")


def test_grade_rules_come_from_the_grading_engine():
    reference = build_reference()

    assert "Grade A ($400 or more a month): Grow. Visited weekly, every 7 days." in reference
    assert "Grade B ($240 to $399 a month): Maintain. Visited bi-weekly, every 14 days." in reference
    assert "Grade C ($60 to $239 a month): Monitor. Visited monthly, every 30 days." in reference
    assert "Grade D (under $60 a month): no standing route stop." in reference


def test_changing_a_threshold_in_the_code_changes_what_the_assistant_is_told(monkeypatch):
    monkeypatch.setattr(assistant_reference, "GRADE_THRESHOLDS", (("A", 500.0), ("B", 240.0), ("C", 60.0)))

    reference = render_reference(REFERENCE_PATH.read_text(encoding="utf-8"))

    assert "Grade A ($500 or more a month)" in reference
    assert "Grade B ($240 to $499 a month)" in reference
    assert "$400" not in reference


def test_the_reference_describes_every_grade_the_engine_can_give():
    reference = build_reference()

    for letter in grading.GRADE_ORDER:
        assert f"Grade {letter} (" in reference


def test_the_reference_holds_rules_only_and_stays_about_a_page():
    reference = build_reference()

    # Small local models lose track of long prompts.
    assert len(reference.split()) < 600
    # No account-level data: nothing that looks like a seeded account name.
    assert not re.search(r"#\d+", reference)


def test_an_unknown_section_name_is_an_error_not_text_for_the_model():
    with pytest.raises(ValueError, match="unknown section"):
        render_reference("# Title\n\n{{made_up_section}}\n")


def test_editor_comments_are_not_sent_to_the_model():
    rendered = render_reference("<!-- note to editors -->\n# Title\n\nBody.\n")

    assert rendered == "# Title\n\nBody."


def test_the_prompt_sends_the_reference_ahead_of_the_live_data():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    response = MagicMock()
    response.json.return_value = {"response": "ok"}
    response.raise_for_status.return_value = None

    try:
        with patch("app.services.chat.httpx.Client") as client_cls:
            client = client_cls.return_value.__enter__.return_value
            client.post.return_value = response
            generate_summary(db, question="What does grade B mean?")
        prompt = client.post.call_args.kwargs["json"]["prompt"]
    finally:
        db.close()

    assert prompt.index("REFERENCE:") < prompt.index("DATA:") < prompt.index("QUESTION: What does grade B mean?")
    assert "Grade B ($240 to $399 a month)" in prompt
    assert "Accounts by grade: A: 0, B: 0, C: 0, D: 0" in prompt
