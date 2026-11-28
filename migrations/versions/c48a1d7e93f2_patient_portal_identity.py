"""add separate patient portal identities and staff-issued invitations

Revision ID: c48a1d7e93f2
Revises: b39f20c681a4
"""

from alembic import op
import sqlalchemy as sa


revision = "c48a1d7e93f2"
down_revision = "b39f20c681a4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "patient_portal_accounts",
        sa.Column("patient_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("facility_slug", sa.String(100), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_login_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"]),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"]),
        sa.ForeignKeyConstraint(["facility_slug"], ["facilities.slug"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_patient_portal_account_patient", "patient_portal_accounts", ["patient_id"], unique=True)
    op.create_index("uq_patient_portal_account_facility_email", "patient_portal_accounts", ["facility_slug", "email"], unique=True)
    op.create_index("idx_patient_portal_account_facility_active", "patient_portal_accounts", ["facility_slug", "is_active"])
    op.create_index("ix_patient_portal_accounts_facility_id", "patient_portal_accounts", ["facility_id"])
    op.create_index("ix_patient_portal_accounts_facility_slug", "patient_portal_accounts", ["facility_slug"])

    op.create_table(
        "patient_portal_invitations",
        sa.Column("patient_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("facility_slug", sa.String(100), nullable=False),
        sa.Column("issued_by_user_id", sa.String(36), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"]),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"]),
        sa.ForeignKeyConstraint(["facility_slug"], ["facilities.slug"]),
        sa.ForeignKeyConstraint(["issued_by_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_patient_portal_invitation_token_hash", "patient_portal_invitations", ["token_hash"], unique=True)
    op.create_index("idx_patient_portal_invitation_patient_expiry", "patient_portal_invitations", ["facility_slug", "patient_id", "expires_at"])
    op.create_index("ix_patient_portal_invitations_facility_id", "patient_portal_invitations", ["facility_id"])
    op.create_index("ix_patient_portal_invitations_facility_slug", "patient_portal_invitations", ["facility_slug"])


def downgrade():
    op.drop_table("patient_portal_invitations")
    op.drop_table("patient_portal_accounts")
