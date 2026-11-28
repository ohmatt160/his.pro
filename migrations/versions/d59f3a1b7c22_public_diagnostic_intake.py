"""add private, idempotent public diagnostic requests

Revision ID: d59f3a1b7c22
Revises: c48a1d7e93f2
"""

from alembic import op
import sqlalchemy as sa


revision = "d59f3a1b7c22"
down_revision = "c48a1d7e93f2"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "public_diagnostic_requests",
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("facility_slug", sa.String(100), nullable=False),
        sa.Column("branch_id", sa.String(36), nullable=True),
        sa.Column("lab_test_id", sa.String(36), nullable=False),
        sa.Column("full_name", sa.String(200), nullable=False),
        sa.Column("email", sa.String(254), nullable=True),
        sa.Column("phone", sa.String(30), nullable=True),
        sa.Column("preferred_date", sa.Date(), nullable=True),
        sa.Column("price_snapshot", sa.Numeric(10, 2), nullable=True),
        sa.Column("currency_snapshot", sa.String(3), nullable=False),
        sa.Column("consent_version", sa.String(32), nullable=False),
        sa.Column("consent_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="RECEIVED"),
        sa.Column("reviewed_by_user_id", sa.String(36), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(200), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            "status IN ('RECEIVED', 'IN_REVIEW', 'ACCEPTED', 'DECLINED')",
            name="ck_public_diagnostic_request_status",
        ),
        sa.CheckConstraint("length(trim(full_name)) > 0", name="ck_public_diagnostic_request_name"),
        sa.CheckConstraint(
            "(email IS NOT NULL AND length(trim(email)) > 0) OR "
            "(phone IS NOT NULL AND length(trim(phone)) > 0)",
            name="ck_public_diagnostic_request_contact",
        ),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"]),
        sa.ForeignKeyConstraint(["facility_slug"], ["facilities.slug"]),
        sa.ForeignKeyConstraint(["branch_id"], ["branches.id"]),
        sa.ForeignKeyConstraint(["lab_test_id"], ["lab_tests.id"]),
        sa.ForeignKeyConstraint(["reviewed_by_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_public_diagnostic_request_idempotency",
        "public_diagnostic_requests",
        ["facility_slug", "idempotency_key"],
        unique=True,
    )
    op.create_index(
        "idx_public_diagnostic_request_tenant_branch_status_created",
        "public_diagnostic_requests",
        ["facility_id", "branch_id", "status", "created_at"],
    )
    op.create_index(
        "idx_public_diagnostic_request_facility_created",
        "public_diagnostic_requests",
        ["facility_slug", "created_at"],
    )


def downgrade():
    op.drop_table("public_diagnostic_requests")
