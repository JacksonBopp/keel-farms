import enum
from datetime import date

from sqlalchemy import Boolean, Date, Float, ForeignKey, Integer, String
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class RepRole(str, enum.Enum):
    SALES_UPSELL = "sales_upsell"
    ROUTE_PEDAL = "route_pedal"


class AccountType(str, enum.Enum):
    LIQUOR_STORE = "liquor_store"
    RESTAURANT = "restaurant"
    GROCERY = "grocery"
    BAR = "bar"
    # Doesn't cleanly match any keyword rule in import_mobisoft.py's
    # classifier (event venues, ambiguous names, etc.) -- better than
    # forcing a wrong guess into one of the other buckets.
    OTHER = "other"


class Rep(Base):
    __tablename__ = "reps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[RepRole] = mapped_column(SAEnum(RepRole), nullable=False)
    # Nullable: some real imported reps (see import_mobisoft.py) have a
    # confirmed long tenure but no known exact hire date -- leaving this
    # None is more honest than fabricating a specific date that would
    # show up as a precise (and wrong) tenure on the dashboard.
    hire_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    accounts: Mapped[list["Account"]] = relationship(back_populates="rep")
    visits: Mapped[list["Visit"]] = relationship(back_populates="rep")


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

    rep: Mapped["Rep"] = relationship(back_populates="accounts")
    visits: Mapped[list["Visit"]] = relationship(back_populates="account")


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


class Visit(Base):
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

    account: Mapped["Account"] = relationship(back_populates="visits")
    rep: Mapped["Rep"] = relationship(back_populates="visits")
