from datetime import date, datetime, timezone

from sqlalchemy import JSON, CheckConstraint, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('client', 'master', 'admin')"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(254), unique=True)
    phone: Mapped[str] = mapped_column(String(20))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="client")
    is_active: Mapped[bool] = mapped_column(default=True)


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(300))
    icon: Mapped[str] = mapped_column(String(30))
    is_active: Mapped[bool] = mapped_column(default=True)
    services: Mapped[list["Service"]] = relationship(back_populates="category")


class Service(Base):
    __tablename__ = "services"
    __table_args__ = (CheckConstraint("price_from >= 0"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    price_from: Mapped[int]
    is_active: Mapped[bool] = mapped_column(default=True)
    category: Mapped[Category] = relationship(back_populates="services", lazy="joined")


class RepairRequest(Base):
    __tablename__ = "repair_requests"
    __table_args__ = (
        CheckConstraint("method IN ('home', 'workshop')"),
        CheckConstraint("status IN ('new', 'accepted', 'in_progress', 'ready', 'completed', 'cancelled')"),
        CheckConstraint("price_estimate IS NULL OR price_estimate >= 0"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    master_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    preferred_master_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    contact_name: Mapped[str] = mapped_column(String(100))
    phone: Mapped[str] = mapped_column(String(20))
    brand: Mapped[str] = mapped_column(String(80))
    model: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text)
    method: Mapped[str] = mapped_column(String(20))
    address: Mapped[str] = mapped_column(String(300))
    preferred_date: Mapped[date | None]
    status: Mapped[str] = mapped_column(String(20), default="new", index=True)
    price_estimate: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(default=utc_now)
    version: Mapped[int] = mapped_column(default=0)

    master: Mapped[User | None] = relationship(foreign_keys=[master_id], lazy="joined")
    preferred_master: Mapped[User | None] = relationship(foreign_keys=[preferred_master_id], lazy="joined")
    items: Mapped[list["RepairLine"]] = relationship(
        order_by="RepairLine.id", cascade="all, delete-orphan", lazy="selectin"
    )
    events: Mapped[list["RepairEvent"]] = relationship(
        order_by="RepairEvent.id", cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def service(self) -> Service:
        return self.items[0].service


class RepairLine(Base):
    __tablename__ = "repair_lines"
    __table_args__ = (
        UniqueConstraint("repair_id", "service_id"),
        CheckConstraint("quantity BETWEEN 1 AND 10"),
        CheckConstraint("unit_price >= 0"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    repair_id: Mapped[int] = mapped_column(ForeignKey("repair_requests.id"), index=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    service_name: Mapped[str] = mapped_column(String(120))
    quantity: Mapped[int]
    unit_price: Mapped[int]
    service: Mapped[Service] = relationship(lazy="joined")


class RepairEvent(Base):
    __tablename__ = "repair_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    repair_id: Mapped[int] = mapped_column(ForeignKey("repair_requests.id"), index=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20))
    note: Mapped[str] = mapped_column(String(600))
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (CheckConstraint("stars BETWEEN 1 AND 5"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    repair_id: Mapped[int] = mapped_column(ForeignKey("repair_requests.id"), unique=True)
    master_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    master_name: Mapped[str] = mapped_column(String(100))
    reviewer_name: Mapped[str] = mapped_column(String(100))
    service_names: Mapped[list[str]] = mapped_column(JSON)
    stars: Mapped[int]
    comment: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(default=utc_now)
