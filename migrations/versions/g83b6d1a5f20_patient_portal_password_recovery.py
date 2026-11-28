"""add patient portal password recovery and token revocation"""

from alembic import op
import sqlalchemy as sa


revision = "g83b6d1a5f20"
down_revision = "f72a5d9c1e30"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "patient_portal_accounts",
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("patient_portal_accounts", sa.Column("email_notification_consent", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("patient_portal_accounts", sa.Column("sms_notification_consent", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("patient_portal_accounts", sa.Column("email_notification_consent_at", sa.DateTime(), nullable=True))
    op.add_column("patient_portal_accounts", sa.Column("sms_notification_consent_at", sa.DateTime(), nullable=True))
    op.create_table(
        "patient_portal_password_resets",
        sa.Column("account_id", sa.String(36), nullable=False),
        sa.Column("patient_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("facility_slug", sa.String(100), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["account_id"], ["patient_portal_accounts.id"]),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"]),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"]),
        sa.ForeignKeyConstraint(["facility_slug"], ["facilities.slug"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_patient_portal_password_reset_hash", "patient_portal_password_resets", ["token_hash"], unique=True)
    op.create_index("idx_patient_portal_password_reset_account_expiry", "patient_portal_password_resets", ["facility_id", "account_id", "expires_at"])
    op.create_index("ix_patient_portal_password_resets_account_id", "patient_portal_password_resets", ["account_id"])
    op.create_index("ix_patient_portal_password_resets_patient_id", "patient_portal_password_resets", ["patient_id"])
    op.create_index("ix_patient_portal_password_resets_facility_id", "patient_portal_password_resets", ["facility_id"])
    op.create_index("ix_patient_portal_password_resets_facility_slug", "patient_portal_password_resets", ["facility_slug"])


def downgrade():
    op.drop_index("ix_patient_portal_password_resets_facility_slug", table_name="patient_portal_password_resets")
    op.drop_index("ix_patient_portal_password_resets_facility_id", table_name="patient_portal_password_resets")
    op.drop_index("ix_patient_portal_password_resets_patient_id", table_name="patient_portal_password_resets")
    op.drop_index("ix_patient_portal_password_resets_account_id", table_name="patient_portal_password_resets")
    op.drop_index("idx_patient_portal_password_reset_account_expiry", table_name="patient_portal_password_resets")
    op.drop_index("uq_patient_portal_password_reset_hash", table_name="patient_portal_password_resets")
    op.drop_table("patient_portal_password_resets")
    op.drop_column("patient_portal_accounts", "sms_notification_consent_at")
    op.drop_column("patient_portal_accounts", "email_notification_consent_at")
    op.drop_column("patient_portal_accounts", "sms_notification_consent")
    op.drop_column("patient_portal_accounts", "email_notification_consent")
    op.drop_column("patient_portal_accounts", "token_version")
