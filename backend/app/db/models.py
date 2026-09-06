import enum
from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text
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
    role: Mapped[RepRole] = mapped_column(SAEnum(RepRole), nullable=False)
    hire_date: Mapped[date] = mapped_column(Date, nullable=False)

    accounts: Mapped[list["Account"]] = relationship(back_populates="rep")
    visits: Mapped[list["Visit"]] = relationship(back_populates="rep")


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    account_type: Mapped[AccountType] = mapped_column(SAEnum(AccountType), nullable=False)
    city: Mapped[str] = mapped_column(String, nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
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
    __tablename__ = "visits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    rep_id: Mapped[int] = mapped_column(ForeignKey("reps.id"), nullable=False)
    visit_date: Mapped[date] = mapped_column(Date, nullable=False)
    sale_amount: Mapped[float] = mapped_column(Float, nullable=False)
    dwell_minutes: Mapped[int] = mapped_column(Integer, nullable=False)

    account: Mapped["Account"] = relationship(back_populates="visits")
    rep: Mapped["Rep"] = relationship(back_populates="visits")
