"""resource detail endpoint: organizations, members, resources, images,
connect requests, daily view dedupe

Revision ID: 0001_resource_detail
Revises:
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_resource_detail"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "organization",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column("site_id", sa.String(36), nullable=False),
        sa.Column("short_name", sa.String(120), nullable=False),
        sa.Column("logo_url", sa.String(500), nullable=False, server_default=""),
        sa.Column("industry_tags", JSON_TYPE, nullable=False, server_default="[]"),
        sa.Column("street_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("contact_phone", sa.String(32), nullable=True),
        sa.Column("contact_email", sa.String(200), nullable=True),
        sa.Column("contact_name", sa.String(64), nullable=True),
        sa.Column("internal_note", sa.Text(), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", TS, nullable=True),
    )
    op.create_index("ix_organization_org_id", "organization", ["org_id"])
    op.create_index("ix_organization_site_id", "organization", ["site_id"])

    op.create_table(
        "member",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column("site_id", sa.String(36), nullable=False),
        sa.Column("display_name", sa.String(80), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", TS, nullable=True),
        sa.UniqueConstraint("token_hash", name="uq_member_token_hash"),
    )
    op.create_index("ix_member_org_id", "member", ["org_id"])
    op.create_index("ix_member_site_id", "member", ["site_id"])

    op.create_table(
        "resource",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "org_id",
            sa.String(36),
            sa.ForeignKey("organization.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("site_id", sa.String(36), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("tags", JSON_TYPE, nullable=False, server_default="[]"),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("reject_reason", sa.String(500), nullable=True),
        sa.Column("internal_note", sa.Text(), nullable=True),
        sa.Column("published_at", TS, nullable=True),
        sa.Column("expire_at", TS, nullable=True),
        sa.Column("view_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", TS, nullable=True),
        sa.CheckConstraint(
            "status IN ('draft','pending_review','published','offline','rejected')",
            name="ck_resource_resource_status_allowed",
        ),
        sa.CheckConstraint("view_count >= 0", name="ck_resource_resource_view_count_non_negative"),
    )
    op.create_index("ix_resource_org_id", "resource", ["org_id"])
    op.create_index("ix_resource_site_id", "resource", ["site_id"])
    op.create_index("ix_resource_listing", "resource", ["site_id", "status", "expire_at"])

    op.create_table(
        "resource_image",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column("site_id", sa.String(36), nullable=False),
        sa.Column(
            "resource_id",
            sa.String(36),
            sa.ForeignKey("resource.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("object_key", sa.String(500), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", TS, nullable=True),
        sa.UniqueConstraint("resource_id", "object_key", name="uq_resource_image_key"),
    )
    op.create_index("ix_resource_image_order", "resource_image", ["resource_id", "sort_order"])

    op.create_table(
        "connect_request",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column("site_id", sa.String(36), nullable=False),
        sa.Column(
            "resource_id",
            sa.String(36),
            sa.ForeignKey("resource.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "member_id",
            sa.String(36),
            sa.ForeignKey("member.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(32), nullable=False, server_default="submitted"),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", TS, nullable=True),
        sa.CheckConstraint(
            "status IN ('submitted','following','connected','cancelled','rejected')",
            name="ck_connect_request_status_allowed",
        ),
    )
    op.create_index("ix_connect_request_org_id", "connect_request", ["org_id"])
    op.create_index("ix_connect_request_site_id", "connect_request", ["site_id"])
    op.create_index(
        "ix_connect_request_lookup",
        "connect_request",
        ["resource_id", "member_id", "status"],
    )

    op.create_table(
        "resource_view_day",
        sa.Column(
            "resource_id",
            sa.String(36),
            sa.ForeignKey("resource.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("actor_key", sa.String(160), primary_key=True),
        sa.Column("view_day", sa.Date(), primary_key=True),
    )
    op.create_index(
        "ix_resource_view_day_lookup", "resource_view_day", ["resource_id", "view_day"]
    )
    op.create_index("ix_resource_view_day_view_day", "resource_view_day", ["view_day"])


def downgrade() -> None:
    op.drop_index("ix_resource_view_day_view_day", table_name="resource_view_day")
    op.drop_index("ix_resource_view_day_lookup", table_name="resource_view_day")
    op.drop_table("resource_view_day")
    op.drop_index("ix_connect_request_lookup", table_name="connect_request")
    op.drop_index("ix_connect_request_site_id", table_name="connect_request")
    op.drop_index("ix_connect_request_org_id", table_name="connect_request")
    op.drop_table("connect_request")
    op.drop_index("ix_resource_image_order", table_name="resource_image")
    op.drop_table("resource_image")
    op.drop_index("ix_resource_listing", table_name="resource")
    op.drop_index("ix_resource_site_id", table_name="resource")
    op.drop_index("ix_resource_org_id", table_name="resource")
    op.drop_table("resource")
    op.drop_index("ix_member_site_id", table_name="member")
    op.drop_index("ix_member_org_id", table_name="member")
    op.drop_table("member")
    op.drop_index("ix_organization_site_id", table_name="organization")
    op.drop_index("ix_organization_org_id", table_name="organization")
    op.drop_table("organization")
