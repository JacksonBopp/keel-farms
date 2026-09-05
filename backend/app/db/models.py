import enum
from datetime import date

from sqlalchemy import Date, Float, ForeignKey, Integer, String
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
