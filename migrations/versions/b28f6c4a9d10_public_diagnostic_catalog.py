"""add opt-in public diagnostic catalog fields

Revision ID: b28f6c4a9d10
Revises: a7c91d2e4f80, f95d7e3a0c26
"""

from alembic import op
import sqlalchemy as sa


revision = "b28f6c4a9d10"
down_revision = ("a7c91d2e4f80", "f95d7e3a0c26")
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("lab_tests", sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("lab_tests", sa.Column("preparation_instructions", sa.Text(), nullable=True))
    op.add_column("lab_tests", sa.Column("turnaround_hours", sa.Integer(), nullable=True))
    op.add_column("lab_tests", sa.Column("currency", sa.String(length=3), nullable=False, server_default="NGN"))
    op.create_index(
        "idx_lab_tests_public_catalog",
        "lab_tests",
        ["facility_slug", "is_active", "is_public", "name"],
    )


def downgrade():
    op.drop_index("idx_lab_tests_public_catalog", table_name="lab_tests")
    op.drop_column("lab_tests", "currency")
    op.drop_column("lab_tests", "turnaround_hours")
    op.drop_column("lab_tests", "preparation_instructions")
    op.drop_column("lab_tests", "is_public")
