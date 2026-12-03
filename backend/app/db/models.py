import enum
from datetime import date, datetime, time, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    false,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class RepRole(str, enum.Enum):
    SALES_UPSELL = "sales_upsell"
    ROUTE_PEDAL = "route_pedal"


class PlanStatus(str, enum.Enum):
    DRAFT = "draft"
    APPROVED = "approved"


class ActivityType(str, enum.Enum):
    """What a planned stop is for (Specification S-4.10). A label only:
    routing treats every stop the same."""

    SALES_VISIT = "sales_visit"
    DELIVERY = "delivery"
    BRAND_AMBASSADOR = "brand_ambassador"


class UnscheduledReason(str, enum.Enum):
    """Why a due account is not a stop in a week's plan (S-3.2). Listed in
    this order of precedence: an account gets the first that applies."""

    NO_LOCATION = "no_location"
    OUTSIDE_SERVICE_AREA = "outside_service_area"
    REP_INACTIVE = "rep_inactive"
    OVER_CAPACITY = "over_capacity"
    DELIVERY_RESTRICTIONS = "delivery_restrictions"


class LocationSource(str, enum.Enum):
    """Where an account's map pin and address came from (S-1.8)."""

    GEOCODED = "geocoded"  # placed by an import's geocoders
    MANAGER = "manager"  # typed or dropped on the map by a manager -- imports keep it


class AccountType(str, enum.Enum):
    LIQUOR_STORE = "liquor_store"
    RESTAURANT = "restaurant"
    GROCERY = "grocery"
    BAR = "bar"
    # Doesn't cleanly match any keyword rule in import_mobisoft.py's
    # classifier (event venues, ambiguous names, etc.) -- better than
    # forcing a wrong guess into one of the other buckets.
    OTHER = "other"


class DataSourceKind(str, enum.Enum):
    """Where prospect candidates come from. Deliberately a small, closed
    set rather than a generic plugin system -- see
    app/services/data_sources.py for why each kind exists.
    """

    FLORIDA_ABT = "florida_abt"
    CSV_UPLOAD = "csv_upload"


class Rep(Base):
    __tablename__ = "reps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    # None = not known yet: the importer creates a rep for a Mobisoft agent
    # code it has never seen (see import_mobisoft.py), and only a manager
    # can say what that person's role is.
    role: Mapped[RepRole | None] = mapped_column(SAEnum(RepRole), nullable=True)
    # Mobisoft's ActiveAgent code (e.g. "0001") -- how imported surveys find
    # their rep. Names can change, so they're never used to match. One code
    # per rep: each code in the export has its own survey numbering and
    # works alongside the others, so none is another rep's second login.
    agent_code: Mapped[str | None] = mapped_column(String, nullable=True, unique=True)
    # Nullable: some real imported reps (see import_mobisoft.py) have a
    # confirmed long tenure but no known exact hire date -- leaving this
    # None is more honest than fabricating a specific date that would
    # show up as a precise (and wrong) tenure on the dashboard.
    hire_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # False once a rep has left. Their visits keep them; the accounts they
    # owned move to the rep the sponsor's route sheet names (import_mobisoft.py).
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # True for a rep the importer created from an unknown agent code, until
    # a manager names them.
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # The rep's standard week, set by a manager (S-3.5): the weekdays they
    # work (0 = Monday), their hours, and the most stops in a day. None =
    # not set: the days and the stop count are then estimated from the
    # rep's check-ins (rep_schedule.py), and the hours are routing_policy.json's.
    standard_weekdays: Mapped[list[int] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    standard_start: Mapped[time | None] = mapped_column(Time, nullable=True)
    standard_end: Mapped[time | None] = mapped_column(Time, nullable=True)
    max_stops_per_day: Mapped[int | None] = mapped_column(Integer, nullable=True)

    accounts: Mapped[list["Account"]] = relationship(back_populates="rep")
    visits: Mapped[list["Visit"]] = relationship(back_populates="rep")
    days_off: Mapped[list["RepDayOff"]] = relationship(back_populates="rep", cascade="all, delete-orphan")
    work_days: Mapped[list["RepWorkDay"]] = relationship(back_populates="rep", cascade="all, delete-orphan")


class RepDayOff(Base):
    """A day a manager has marked a rep unavailable (Specification S-3.10):
    route generation gives that rep no stops that day."""

    __tablename__ = "rep_days_off"
    __table_args__ = (UniqueConstraint("rep_id", "day", name="uq_rep_days_off_rep_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rep_id: Mapped[int] = mapped_column(ForeignKey("reps.id"), nullable=False, index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False)

    rep: Mapped["Rep"] = relationship(back_populates="days_off")


class RepWorkDay(Base):
    """A day a manager has set a rep to work in one particular week (S-3.5),
    with that day's hours -- a day outside their standard week, or one with
    different hours. None = the rep's standard hours. A day off (RepDayOff)
    on the same day wins."""

    __tablename__ = "rep_work_days"
    __table_args__ = (UniqueConstraint("rep_id", "day", name="uq_rep_work_days_rep_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rep_id: Mapped[int] = mapped_column(ForeignKey("reps.id"), nullable=False, index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    start: Mapped[time | None] = mapped_column(Time, nullable=True)
    end: Mapped[time | None] = mapped_column(Time, nullable=True)

    rep: Mapped["Rep"] = relationship(back_populates="work_days")


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    account_type: Mapped[AccountType] = mapped_column(SAEnum(AccountType), nullable=False)
    city: Mapped[str] = mapped_column(String, nullable=False)
    # Nullable: real accounts imported without a resolvable address (see
    # import_mobisoft.py) aren't geocoded yet. Still shown in every
    # table/performance view; excluded only from map pins and anything
    # that does distance math (routing, prospecting, activations).
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    rep_id: Mapped[int] = mapped_column(ForeignKey("reps.id"), nullable=False)
    # Specification 3.2.2 -- a manager's business judgment overriding the
    # computed cadence. override_weekday is stored/returned but NOT
    # enforced by generate_routes() (see recommendation.py and routing.py):
    # there's no per-day bucketing in the route model today, so this is
    # an annotation only, not a routing constraint.
    override_interval_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    override_weekday: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # A manager's pinned grade letter, overriding grade_account()'s computed
    # one entirely (not just the interval/weekday) -- see grading.py.
    override_grade: Mapped[str | None] = mapped_column(String, nullable=True)
    # When the store will take a visit (Specification S-3.11), set by a
    # manager: weekdays it can't (0 = Monday), and the hours it receives.
    # Route generation keeps every stop off a blocked day and inside the
    # hours, using planned arrival times (arrival.py).
    # Who set the pin and address: an import's geocoder, or a manager --
    # whose fix later imports leave alone. Null on accounts placed before
    # this was recorded, and on accounts with no pin.
    location_source: Mapped[LocationSource | None] = mapped_column(
        SAEnum(LocationSource, native_enum=False, length=10), nullable=True
    )
    blocked_weekdays: Mapped[list[int] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    receiving_start: Mapped[time | None] = mapped_column(Time, nullable=True)
    receiving_end: Mapped[time | None] = mapped_column(Time, nullable=True)
    street_address: Mapped[str | None] = mapped_column(String, nullable=True)
    zip_code: Mapped[str | None] = mapped_column(String, nullable=True)
    # Specification 1.2.1 -- the matching customer name in QuickBooks, which
    # spells names differently from Mobisoft ("Beef O'Brady's" vs "Beef O
    # Bradys"). Null when no confident match was found; those land in
    # account_matching_review.csv for a person to resolve (Spec 1.2.2).
    quickbooks_name: Mapped[str | None] = mapped_column(String, nullable=True)
    # Mobisoft's customer code (CustCode) -- how imported surveys find their
    # account, since a customer's name can be re-spelled in Mobisoft. Null
    # for accounts added by hand or by another import until Mobisoft
    # surveys arrive under the same name.
    mobisoft_code: Mapped[str | None] = mapped_column(String, nullable=True, unique=True)
    # The Accounts tab's manual add/deactivate -- an inactive account is
    # hidden from routing/grading but kept (with its visit history) rather
    # than deleted.
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=lambda: datetime.now(tz=timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(tz=timezone.utc), onupdate=lambda: datetime.now(tz=timezone.utc)
    )

    rep: Mapped["Rep"] = relationship(back_populates="accounts")
    visits: Mapped[list["Visit"]] = relationship(back_populates="account")
    monthly_sales: Mapped[list["MonthlySales"]] = relationship(back_populates="account")
    route_snapshot: Mapped["RouteSnapshot | None"] = relationship(
        back_populates="account", uselist=False, cascade="all, delete-orphan"
    )


class Prospect(Base):
    """A not-yet-customer account -- a candidate worth pursuing, not an
    active delivery account. Unlike Account, has no rep or visit history.
    """

    __tablename__ = "prospects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    account_type: Mapped[AccountType] = mapped_column(SAEnum(AccountType), nullable=False)
    city: Mapped[str] = mapped_column(String, nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    # Real prospects come from Florida's public alcohol license file (see
    # import_prospects.py); the synthetic demo seed leaves these null.
    street_address: Mapped[str | None] = mapped_column(String, nullable=True)
    zip_code: Mapped[str | None] = mapped_column(String, nullable=True)
    license_number: Mapped[str | None] = mapped_column(String, nullable=True, unique=True)
    license_series: Mapped[str | None] = mapped_column(String, nullable=True)

    # Both nullable: the original synthetic seed prospects (app/db/seed.py)
    # have neither, since they didn't come from any real DataSource.
    source_id: Mapped[int | None] = mapped_column(ForeignKey("data_sources.id"), nullable=True)
    # A stable per-record identifier from the source (the state license
    # number for Florida ABT, a content hash for a CSV upload) -- lets a
    # repeated refresh update/skip records it's already seen instead of
    # creating duplicates every time.
    external_ref: Mapped[str | None] = mapped_column(String, nullable=True)

    source: Mapped["DataSource | None"] = relationship(back_populates="prospects")


class DataSource(Base):
    """A configured place to pull prospect candidates from -- lets the
    team add/remove sources without a code change each time, since the
    real answer keeps shifting (synthetic placeholder data, Florida's
    public ABT license feed, a file Keel hands over directly). See
    app/services/data_sources.py for the actual import logic per kind.
    """

    __tablename__ = "data_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[DataSourceKind] = mapped_column(SAEnum(DataSourceKind), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Raw CSV text for kind=CSV_UPLOAD -- stored directly in the DB rather
    # than on disk, since a prototype has no durable filesystem to rely on
    # (e.g. a hosted demo's filesystem is ephemeral) and these files are
    # small (a business list, not a data warehouse export).
    uploaded_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_refresh_status: Mapped[str | None] = mapped_column(String, nullable=True)
    last_refresh_message: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(tz=timezone.utc)
    )

    prospects: Mapped[list["Prospect"]] = relationship(back_populates="source")


class Visit(Base):
    """An in-person visit. From Mobisoft, one per account per day: a rep
    may file several surveys on one visit, e.g. to record an updated order
    total (AGENTS D8). Phone calls are not visits -- see Call."""

    __tablename__ = "visits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    rep_id: Mapped[int] = mapped_column(ForeignKey("reps.id"), nullable=False)
    visit_date: Mapped[date] = mapped_column(Date, nullable=False)
    sale_amount: Mapped[float] = mapped_column(Float, nullable=False)
    # Nullable: Mobisoft's export has no dwell/time-on-site data at all
    # (see import_mobisoft.py), unlike the synthetic seed data.
    dwell_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Specification 2.3.1 (new-POD tracking) -- from Mobisoft's Incentive
    # column, which lists "New POD" among a comma-separated set of
    # incentive tags on the row (see import_mobisoft.py). Defaults False
    # for the synthetic seed data, which has no equivalent concept.
    is_new_pod: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # True when the day's surveys carry more than one invoice number.
    # sale_amount is then the largest of them (or their sum -- the
    # "same_day_invoices" rule in sources/mobisoft_surveys.json) until the
    # sponsor says whether the second is a revision or an extra order
    # (decision sheet A4h).
    several_invoices: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    account: Mapped["Account"] = relationship(back_populates="visits")
    rep: Mapped["Rep"] = relationship(back_populates="visits")


class Call(Base):
    """A phone call logged in Mobisoft (a survey of Type "Call"). Kept out
    of visits, so it never counts as a stop, resets "days since last
    visit", or lowers the order rate -- calls never carry an order
    (AGENTS D9, D21)."""

    __tablename__ = "calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False, index=True)
    rep_id: Mapped[int] = mapped_column(ForeignKey("reps.id"), nullable=False)
    call_date: Mapped[date] = mapped_column(Date, nullable=False)
    # The Mobisoft survey (DocNum) it came from.
    survey_id: Mapped[str] = mapped_column(String, nullable=False, unique=True)

    account: Mapped["Account"] = relationship()
    rep: Mapped["Rep"] = relationship()


class RouteSnapshot(Base):
    """Latest aggregate values from the sponsor's manual route sheet."""

    __tablename__ = "route_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), unique=True, nullable=False)
    source_file: Mapped[str] = mapped_column(String, nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(tz=timezone.utc)
    )
    total_sales: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    sales_visits: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_visits: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sales_per_visit: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    sales_frequency_per_month: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    sale_percent_per_visit: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    source_grade: Mapped[str | None] = mapped_column(String, nullable=True)
    source_service_frequency: Mapped[str | None] = mapped_column(String, nullable=True)
    route_priority: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_action: Mapped[str | None] = mapped_column(String, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    account: Mapped["Account"] = relationship(back_populates="route_snapshot")


class RoutePlan(Base):
    """A persisted, editable snapshot of a generated route -- unlike
    generate_routes() (recomputed fresh every request), this is what lets
    a manager add/remove/move/lock stops and approve a final version.
    Feature 5, Manager Control.

    One plan per calendar week (Monday-Sunday), identified by week_start --
    opening any day of a week resolves to that week's plan, created from
    the suggested route the first time (see manager_control.open_week).
    """

    __tablename__ = "route_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Always a Monday. Unique: a week never has two competing plans.
    week_start: Mapped[date] = mapped_column(Date, nullable=False, unique=True, index=True)
    # The date the suggested route was calculated from -- the week_start
    # today, kept separate so that can change without a schema change.
    as_of: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[PlanStatus] = mapped_column(SAEnum(PlanStatus), nullable=False, default=PlanStatus.DRAFT)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Whether the plan recorded its unscheduled due accounts when it was
    # made (False on plans saved before that list existed).
    unscheduled_recorded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    # How its stop order was worked out when it was made or last re-optimized
    # (S-N3.1): True = road distances, False = straight-line because road
    # routing was unavailable, None = a plan saved before this was recorded.
    built_with_road_distances: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    stops: Mapped[list["RoutePlanStop"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", order_by="RoutePlanStop.stop_order"
    )
    unscheduled: Mapped[list["RoutePlanUnscheduled"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", order_by="RoutePlanUnscheduled.id"
    )


class RoutePlanStop(Base):
    __tablename__ = "route_plan_stops"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("route_plans.id"), nullable=False)
    rep_id: Mapped[int] = mapped_column(ForeignKey("reps.id"), nullable=False)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    stop_order: Mapped[int] = mapped_column(Integer, nullable=False)
    # Locked stops keep their exact position through reoptimize_plan();
    # manually_added distinguishes a manager-added stop from one that came
    # from the original generate_routes() snapshot (Story 5.1/5.2).
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    manually_added: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Removing a stop hides it rather than deleting the row, so the plan
    # remembers the manager's decision: a removed stop can be restored,
    # and is never re-suggested into the same plan as if it were new.
    removed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # The stop's position in the original suggestion (None for stops a
    # manager added) -- lets the plan report what changed without
    # recomputing a suggestion that may itself have moved since.
    original_stop_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The day of the week the stop is driven on. Drivers work from a daily
    # route, so a rep's week is a set of day trips, each starting at Keel
    # Farms. Null only on plans saved before days were stored.
    day_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The day the original suggestion put it on (None for stops a manager
    # added), so the plan can tell a stop moved to another day from one
    # that only shifted because something else moved.
    original_day_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Stored as text, not a database enum type, so adding a kind later is a
    # code change rather than a type migration.
    activity_type: Mapped[ActivityType] = mapped_column(
        SAEnum(ActivityType, native_enum=False, length=20),
        nullable=False,
        default=ActivityType.SALES_VISIT,
        server_default=ActivityType.SALES_VISIT.name,
    )

    plan: Mapped["RoutePlan"] = relationship(back_populates="stops")
    rep: Mapped["Rep"] = relationship()
    account: Mapped["Account"] = relationship()


class RoutePlanUnscheduled(Base):
    """A due account the plan didn't schedule, and why (S-3.2, S-3.7) --
    recorded when the plan is made, since "over capacity" can't be told
    apart from "came due later" afterwards. Each due account is a stop or
    one of these, never both."""

    __tablename__ = "route_plan_unscheduled"
    __table_args__ = (UniqueConstraint("plan_id", "account_id", name="uq_route_plan_unscheduled_plan_account"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("route_plans.id"), nullable=False, index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    # The account's rep when the plan was made.
    rep_id: Mapped[int] = mapped_column(ForeignKey("reps.id"), nullable=False)
    reason: Mapped[UnscheduledReason] = mapped_column(SAEnum(UnscheduledReason, native_enum=False, length=30), nullable=False)
    # The specifics shown to the manager ("112 mi from Keel Farms (limit 80)").
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    # Grade and due date when the plan was made: the order S-3.7 is checked in.
    grade: Mapped[str | None] = mapped_column(String(3), nullable=True)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)

    plan: Mapped["RoutePlan"] = relationship(back_populates="unscheduled")
    account: Mapped["Account"] = relationship()
    rep: Mapped["Rep"] = relationship()


class ImportBatch(Base):
    """One run of an importer over one source file -- the import history a
    manager sees, and what each run did. A run is recorded even when it
    changed nothing, so re-importing the same file is visible rather than
    silent (AGENTS D13).
    """

    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Which kind of file this was, e.g. "mobisoft_surveys".
    source: Mapped[str] = mapped_column(String, nullable=False)
    filename: Mapped[str] = mapped_column(String, nullable=False)
    # The exact file contents, so an identical re-upload can be recognized.
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(tz=timezone.utc)
    )
    rows_in_file: Mapped[int] = mapped_column(Integer, nullable=False)
    rows_used: Mapped[int] = mapped_column(Integer, nullable=False)
    rows_left_out: Mapped[int] = mapped_column(Integer, nullable=False)
    visits_added: Mapped[int] = mapped_column(Integer, nullable=False)
    # Existing visits whose day got another survey in this file (e.g. a
    # later re-filing of the order total), so their values were recomputed.
    visits_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    calls_added: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # How the file compared with the records already stored (see
    # SourceRow; for Mobisoft a record is one survey): first seen /
    # identical / different (held for review) / newly missing from the
    # export (flagged, not deleted).
    records_new: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_unchanged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_changed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_missing: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    problems: Mapped[list["ImportRowProblem"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", order_by="ImportRowProblem.line"
    )


class ImportRowProblem(Base):
    """A row an import left out (severity "error") or imported with a caveat
    ("note"), with its cells exactly as the file had them -- so the problem
    can be shown in the app and fixed at the source, not just logged.
    """

    __tablename__ = "import_row_problems"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), nullable=False, index=True)
    # Line in the file, counting the header as 1.
    line: Mapped[int] = mapped_column(Integer, nullable=False)
    severity: Mapped[str] = mapped_column(String, nullable=False)
    message: Mapped[str] = mapped_column(String, nullable=False)
    # Export column name -> cell text.
    raw_cells: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)

    batch: Mapped["ImportBatch"] = relationship(back_populates="problems")


class SourceRowStatus(str, enum.Enum):
    ACTIVE = "active"
    # A later upload had different values for this row. The stored values
    # stay in use; the new ones wait in pending_field_values for a person.
    CHANGED = "changed"
    # The row is no longer in the (full-history) export -- possibly deleted
    # in Mobisoft. Flagged for a person; nothing built from it is deleted.
    MISSING = "missing"
    # A person turned the change down: the stored values stay, and the
    # declined values are kept in pending_field_values so the same change
    # isn't flagged again on the next upload (a different one is).
    REJECTED = "rejected"


class SourceRow(Base):
    """One record of a source, as the system currently believes it -- keyed
    by the record's stable identity in that source, so a re-upload of the
    full history can be compared record by record (AGENTS D4, D13).

    For Mobisoft a record is one survey, keyed by its DocNum. A survey spans
    one file row per invoice (a few carry two or three), so its invoices are
    kept together here: editing any of them -- even an invoice number -- shows
    up as a change to the survey, not as one survey deleted and another added.

    field_values holds the parsed fields (dates, amounts, codes) and is what
    comparisons use, so the same data uploaded as .csv and as .xlsx -- whose
    raw cell text differs -- compares as unchanged. raw_cells keeps each file
    row's cell text, for showing a person.
    """

    __tablename__ = "source_rows"
    __table_args__ = (UniqueConstraint("source", "row_key", name="uq_source_rows_source_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String, nullable=False)
    row_key: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default=SourceRowStatus.ACTIVE.value)
    field_values: Mapped[dict] = mapped_column(JSON, nullable=False)
    # One {column: cell text} per file row of the record.
    raw_cells: Mapped[list] = mapped_column(JSON, nullable=False)
    pending_field_values: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    pending_raw_cells: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    first_batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), nullable=False)
    # The latest import whose file contained this row.
    last_seen_batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), nullable=False)


class MonthlySales(Base):
    """One customer's booked revenue for one calendar month, from the
    QuickBooks "Sales by Customer Summary" exports (2022 onward). Mobisoft
    only covers 2026, so this is the only source of year-over-year and
    seasonal history. account_id is null for QuickBooks customers with no
    matching Mobisoft account -- typically customers who bought in past
    years but haven't been visited in 2026.
    """

    __tablename__ = "monthly_sales"
    __table_args__ = (UniqueConstraint("customer_name", "year", "month", name="uq_monthly_sales_customer_month"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    customer_name: Mapped[str] = mapped_column(String, nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)

    account: Mapped["Account | None"] = relationship(back_populates="monthly_sales")


class AccountGradeHistory(Base):
    """An account's grade over time (AGENTS D24). A row is written when the
    grade changes, or when the account starts or stops being watched for a
    drop -- after each Mobisoft import, and when a manager pins or unpins a
    grade. The latest row is the grade the next import compares against
    (see grading.py: a small drop is watched before the grade comes down).
    """

    __tablename__ = "account_grade_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False, index=True)
    # The day the grade was worked out for.
    recorded_on: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(tz=timezone.utc)
    )
    grade: Mapped[str] = mapped_column(String, nullable=False)  # A | B | C | D | TBD
    # Null on an account's first row.
    previous_grade: Mapped[str | None] = mapped_column(String, nullable=True)
    # "watching" (just under its cutoff, kept for now), "dropped" (demoted
    # after being watched) or "falling_fast" (demoted at once); null otherwise.
    flag: Mapped[str | None] = mapped_column(String, nullable=True)
    monthly_sales: Mapped[float] = mapped_column(Float, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    # What wrote it: "first" (the account's first grade), "import" or "manager".
    cause: Mapped[str] = mapped_column(String, nullable=False)
    # The import that wrote it; null for a manager's change.
    import_batch_id: Mapped[int | None] = mapped_column(ForeignKey("import_batches.id"), nullable=True)

    account: Mapped["Account"] = relationship()
