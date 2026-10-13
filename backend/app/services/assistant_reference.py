"""The Assistant's standing background: what the dashboard's terms and
rules mean, sent ahead of the live data in every prompt (see chat.py).

The wording lives in assistant_reference.md so it can be edited without
touching code. The rules themselves are not typed there: each {{name}}
in the file is filled in here from the same constants the grading,
recommendation and routing services use. Change a threshold in one of
those and the Assistant's explanation changes with it, instead of
quietly describing last month's rule.

Deliberately holds no account data. Counts and names go stale the day
after they are written; those reach the model fresh from the database
on every question.
"""

import re
from functools import lru_cache
from pathlib import Path

from app.services.grading import (
    DROP_LAST_YEAR_SALES,
    GRADE_LOOKBACK_DAYS,
    GRADE_PLAYBOOK,
    GRADE_THRESHOLDS,
)
from app.services.recommendation import CHRONIC_ZERO_RATE, LOOKBACK_DAYS, TARGET_SALE_PER_STOP
from app.services.rep_schedule import DEFAULT_STOPS_PER_DAY, SCHEDULE_LOOKBACK_DAYS
from app.services.routing import MAX_DAY_LOOP_MILES, SERVICE_RADIUS_MILES

REFERENCE_PATH = Path(__file__).with_name("assistant_reference.md")

_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


def _grade_rules() -> str:
    lines = [
        f"- Every account is graded A to D on its average monthly sales over the last {GRADE_LOOKBACK_DAYS} days.",
    ]
    ceiling: float | None = None
    for letter, floor in GRADE_THRESHOLDS:
        action, frequency, interval = GRADE_PLAYBOOK[letter]
        band = f"${floor:,.0f} or more a month" if ceiling is None else f"${floor:,.0f} to ${ceiling - 1:,.0f} a month"
        lines.append(f"- Grade {letter} ({band}): {action}. Visited {frequency.lower()}, every {interval} days.")
        ceiling = floor
    lines += [
        (
            f"- Grade D (under ${ceiling:,.0f} a month): no standing route stop. It is \"Drop\" if the account "
            f"sold ${DROP_LAST_YEAR_SALES:,.0f} or more last year and has fallen off, which is worth a call to "
            'find out why. Otherwise it is "Call Only": check in by phone.'
        ),
        "- A new account with no visits yet has no grade. It should be visited to set a baseline.",
        "- A manager can pin a visit interval on any account. A pinned interval overrides the grade's schedule.",
    ]
    return "\n".join(lines)


def _status_rules() -> str:
    target = f"${TARGET_SALE_PER_STOP:,.0f}"
    return "\n".join(
        [
            f"- Status looks at an account's stops over the last {LOOKBACK_DAYS} days against a target of {target} a stop.",
            f"- Increase frequency: averaging well above {target} a stop. Worth visiting more or upselling.",
            f"- Maintain: averaging at or above {target} a stop.",
            f"- Below target: averaging under {target} a stop.",
            f"- Review: {CHRONIC_ZERO_RATE:.0%} or more of recent stops sold nothing.",
            "- On demand: every recent stop sold nothing. Visit only if the customer asks.",
            "- Grade and status are separate. Grade sets how often to visit; status explains how the visits are going.",
        ]
    )


def _route_rules() -> str:
    return "\n".join(
        [
            "- A stop is due when the account's visit interval has passed since its last visit.",
            f"- Accounts more than {SERVICE_RADIUS_MILES:.0f} miles from Keel Farms are handled by phone or shipping, not routed.",
            "- Each rep's week is split into day trips that start from Keel Farms.",
            (
                f"- A rep's work days and stops per day come from their own check-ins over the last "
                f"{SCHEDULE_LOOKBACK_DAYS} days. With too little history the plan assumes Monday to Friday, "
                f"about {DEFAULT_STOPS_PER_DAY} stops a day."
            ),
            f"- A day trip is kept under about {MAX_DAY_LOOP_MILES:.0f} miles out and back.",
            "- When a rep has more due stops than their week holds, grades A and B are scheduled first.",
        ]
    )


_SECTIONS = {
    "grade_rules": _grade_rules,
    "status_rules": _status_rules,
    "route_rules": _route_rules,
}


def render_reference(template: str) -> str:
    """Fills in the {{name}} sections and drops editor comments. An unknown
    name is an error rather than text the model would read literally.
    """

    def fill(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in _SECTIONS:
            raise ValueError(f"assistant_reference.md uses an unknown section: {{{{{name}}}}}")
        return _SECTIONS[name]()

    text = _PLACEHOLDER.sub(fill, _COMMENT.sub("", template))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


@lru_cache(maxsize=1)
def build_reference() -> str:
    """The rendered reference, read once per process."""
    return render_reference(REFERENCE_PATH.read_text(encoding="utf-8"))
