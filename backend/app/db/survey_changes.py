"""A person's decision on a Mobisoft survey that changed in a later export.

An upload never overwrites a stored survey (AGENTS D13): the new values
wait in SourceRow.pending_field_values. Accepting them makes them the
survey's values and recomputes what was built from it -- the visit on its
old day and, if the date or customer changed, its new day (a day left with
no surveys loses its visit), or its call. Rejecting keeps the stored values
and remembers the declined ones, so the same change isn't flagged again.

The caller commits.
"""

from datetime import date

from sqlalchemy import select

from app.db.import_mobisoft import (
    IMPORT_SOURCE,
    classify_account_type,
    combine_day,
    ensure_reps,
    is_call,
    placeholder_rep_name,
    same_day_invoice_rule,
    set_visit_values,
)
from app.db.models import Account, Call, Rep, SourceRow, SourceRowStatus, Visit


class SurveyNotFoundError(Exception):
    pass


class NoChangeToDecideError(Exception):
    pass


def _survey(db, survey_id: str) -> SourceRow:
    row = db.execute(
        select(SourceRow).where(SourceRow.source == IMPORT_SOURCE, SourceRow.row_key == survey_id)
    ).scalar_one_or_none()
    if row is None:
        raise SurveyNotFoundError(f"No stored survey {survey_id}")
    return row


def _account_for(db, survey: dict, reps_by_code: dict[str, Rep]) -> Account:
    """The survey's account by customer code -- created (as an import
    would) if the accepted change moved the survey to a code with none."""
    account = db.execute(select(Account).where(Account.mobisoft_code == survey["cust_code"])).scalar_one_or_none()
    if account is None:
        account = Account(
            name=survey["cust_name"],
            account_type=classify_account_type(survey["cust_name"]),
            city="Unknown",
            latitude=None,
            longitude=None,
            rep=reps_by_code[survey["agent_code"]],
            mobisoft_code=survey["cust_code"],
        )
        db.add(account)
        db.flush()
    return account


def _refresh_visit(db, cust_code: str, visit_date: str, reps_by_code: dict[str, Rep], rule: str) -> str | None:
    """Recompute one account-day's visit from the day's stored surveys.
    Returns "added", "updated", "removed", or None (no account, nothing to do)."""
    account = db.execute(select(Account).where(Account.mobisoft_code == cust_code)).scalar_one_or_none()
    if account is None:
        return None
    surveys = sorted(
        (
            row.field_values
            for row in db.execute(select(SourceRow).where(SourceRow.source == IMPORT_SOURCE)).scalars()
            if row.field_values["cust_code"] == cust_code
            and row.field_values["visit_date"] == visit_date
            and not is_call(row.field_values)
        ),
        key=lambda s: s["survey_id"],
    )
    day = date.fromisoformat(visit_date)
    visit = db.execute(select(Visit).where(Visit.account_id == account.id, Visit.visit_date == day)).scalar_one_or_none()
    if not surveys:
        if visit is None:
            return None
        db.delete(visit)
        return "removed"
    outcome = "updated"
    if visit is None:
        visit = Visit(account=account, visit_date=day, dwell_minutes=None)
        db.add(visit)
        outcome = "added"
    set_visit_values(visit, combine_day(surveys, rule, account.rep.agent_code), reps_by_code)
    return outcome


def accept_change(db, survey_id: str) -> list[str]:
    """Make the survey's pending values its values and recompute its visits
    or call. Also allowed for a change that was rejected before. Returns
    what changed, in words."""
    row = _survey(db, survey_id)
    if row.status not in (SourceRowStatus.CHANGED.value, SourceRowStatus.REJECTED.value) or not row.pending_field_values:
        raise NoChangeToDecideError(f"Survey {survey_id} has no change waiting for a decision")
    old, new = row.field_values, row.pending_field_values
    row.field_values, row.raw_cells = new, row.pending_raw_cells
    row.pending_field_values = row.pending_raw_cells = None
    row.status = SourceRowStatus.ACTIVE.value
    db.flush()

    reps_by_code, new_codes = ensure_reps(db, {new["agent_code"]})
    effects = [f"new rep '{placeholder_rep_name(code)}' to name" for code in new_codes]
    account = _account_for(db, new, reps_by_code)

    call = db.execute(select(Call).where(Call.survey_id == survey_id)).scalar_one_or_none()
    if is_call(new):
        if call is None:
            call = Call(survey_id=survey_id)
            db.add(call)
            effects.append("call added")
        else:
            effects.append("call updated")
        call.account, call.rep = account, reps_by_code[new["agent_code"]]
        call.call_date = date.fromisoformat(new["visit_date"])
    elif call is not None:
        db.delete(call)
        effects.append("call removed")
    db.flush()

    rule = same_day_invoice_rule()
    for cust_code, visit_date in sorted({(old["cust_code"], old["visit_date"]), (new["cust_code"], new["visit_date"])}):
        outcome = _refresh_visit(db, cust_code, visit_date, reps_by_code, rule)
        if outcome:
            effects.append(f"visit on {visit_date} {outcome}")
    db.flush()
    return effects


def reject_change(db, survey_id: str) -> None:
    """Keep the stored values. The declined values stay in
    pending_field_values, so an upload carrying them again isn't flagged."""
    row = _survey(db, survey_id)
    if row.status != SourceRowStatus.CHANGED.value:
        raise NoChangeToDecideError(f"Survey {survey_id} has no change waiting for a decision")
    row.status = SourceRowStatus.REJECTED.value
    db.flush()
