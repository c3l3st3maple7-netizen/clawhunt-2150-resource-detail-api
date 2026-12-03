"""SQLAlchemy 2 models for the mini-program member space (fictional data only).

Conventions from the platform contract that this module carries:
  * every business table has id (UUID), org_id, site_id, created_at, created_by,
    updated_at and deleted_at (soft delete);
  * money is out of scope for this ticket;
  * private publisher columns (contact_phone / contact_email / contact_name /
    internal_note) exist on purpose, so the response whitelist is proven by tests.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

JSONType = JSON().with_variant(JSONB, "postgresql")


NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


RESOURCE_STATUSES = ("draft", "pending_review", "published", "offline", "rejected")
CONNECT_REQUEST_STATUSES = ("submitted", "following", "connected", "cancelled", "rejected")
ACTIVE_CONNECT_STATUSES = ("submitted", "following", "connected")
CLOSED_RESOURCE_STATUSES = ("offline", "rejected")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Organization(TimestampMixin, Base):
    """A member enterprise. Also the publisher of the resources it posts."""

    __tablename__ = "organization"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    site_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    short_name: Mapped[str] = mapped_column(String(120), nullable=False)
    logo_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    industry_tags: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    street_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # --- private columns: never part of the response whitelist -----------------
    contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    contact_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    internal_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    resources: Mapped[list[Resource]] = relationship(back_populates="publisher")


class Member(TimestampMixin, Base):
    __tablename__ = "member"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    site_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    # only the SHA-256 digest of the bearer token is stored
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (UniqueConstraint("token_hash", name="uq_member_token_hash"),)


class Resource(TimestampMixin, Base):
    __tablename__ = "resource"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organization.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    site_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tags: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    reject_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    internal_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    expire_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    view_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    publisher: Mapped[Organization] = relationship(
        back_populates="resources", foreign_keys=[org_id]
    )
    images: Mapped[list[ResourceImage]] = relationship(
        back_populates="resource",
        order_by="ResourceImage.sort_order",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('draft','pending_review','published','offline','rejected')",
            name="resource_status_allowed",
        ),
        CheckConstraint("view_count >= 0", name="resource_view_count_non_negative"),
        Index("ix_resource_listing", "site_id", "status", "expire_at"),
    )


class ResourceImage(TimestampMixin, Base):
    __tablename__ = "resource_image"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(36), nullable=False)
    site_id: Mapped[str] = mapped_column(String(36), nullable=False)
    resource_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("resource.id", ondelete="CASCADE"), nullable=False
    )
    object_key: Mapped[str] = mapped_column(String(500), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    resource: Mapped[Resource] = relationship(back_populates="images")

    __table_args__ = (
        UniqueConstraint("resource_id", "object_key", name="uq_resource_image_key"),
        Index("ix_resource_image_order", "resource_id", "sort_order"),
    )


class ConnectRequest(TimestampMixin, Base):
    __tablename__ = "connect_request"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    site_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    resource_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("resource.id", ondelete="CASCADE"), nullable=False
    )
    member_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("member.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="submitted")

    __table_args__ = (
        CheckConstraint(
            "status IN ('submitted','following','connected','cancelled','rejected')",
            name="connect_request_status_allowed",
        ),
        Index("ix_connect_request_lookup", "resource_id", "member_id", "status"),
    )


class ResourceViewDay(Base):
    """One row per actor x resource x natural day (the dedupe key itself)."""

    __tablename__ = "resource_view_day"

    resource_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("resource.id", ondelete="CASCADE"), primary_key=True
    )
    actor_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    view_day: Mapped[date] = mapped_column(Date, primary_key=True, index=True)

    __table_args__ = (
        Index("ix_resource_view_day_lookup", "resource_id", "view_day"),
    )


def new_id() -> str:
    return str(uuid.uuid4())


__all__ = [
    "ACTIVE_CONNECT_STATUSES",
    "Base",
    "CLOSED_RESOURCE_STATUSES",
    "CONNECT_REQUEST_STATUSES",
    "ConnectRequest",
    "Member",
    "Organization",
    "RESOURCE_STATUSES",
    "Resource",
    "ResourceImage",
    "ResourceViewDay",
    "TimestampMixin",
    "new_id",
    "utcnow",
]
