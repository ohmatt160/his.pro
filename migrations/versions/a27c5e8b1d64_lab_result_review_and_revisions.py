"""add result draft, review, release, and immutable revision fields

Revision ID: a27c5e8b1d64
Revises: a17d9c4e2b63
"""

from alembic import op
import sqlalchemy as sa


revision = "a27c5e8b1d64"
down_revision = "a17d9c4e2b63"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("lab_results") as batch_op:
        batch_op.add_column(sa.Column("status", sa.String(length=24), server_default="RELEASED", nullable=False))
        batch_op.add_column(sa.Column("entered_by_user_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("reviewed_by_user_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("reviewed_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("released_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("revision_number", sa.Integer(), server_default="1", nullable=False))
        batch_op.add_column(sa.Column("amendment_reason", sa.Text(), nullable=True))
        batch_op.create_foreign_key("fk_lab_results_entered_by_user_id_users", "users", ["entered_by_user_id"], ["id"])
        batch_op.create_foreign_key("fk_lab_results_reviewed_by_user_id_users", "users", ["reviewed_by_user_id"], ["id"])

    op.create_table(
        "lab_result_revisions",
        sa.Column("result_id", sa.String(length=36), nullable=False),
        sa.Column("order_id", sa.String(length=36), nullable=False),
        sa.Column("facility_id", sa.String(length=36), nullable=False),
        sa.Column("facility_slug", sa.String(length=100), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("value", sa.String(length=100), nullable=True),
        sa.Column("is_abnormal", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("amendment_reason", sa.Text(), nullable=True),
        sa.Column("entered_by_user_id", sa.String(length=36), nullable=True),
        sa.Column("released_by_user_id", sa.String(length=36), nullable=True),
        sa.Column("released_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["entered_by_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"]),
        sa.ForeignKeyConstraint(["facility_slug"], ["facilities.slug"]),
        sa.ForeignKeyConstraint(["order_id"], ["lab_orders.id"]),
        sa.ForeignKeyConstraint(["released_by_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["result_id"], ["lab_results.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_lab_result_revisions_version", "lab_result_revisions", ["result_id", "revision_number"], unique=True)
    op.create_index("idx_lab_result_revisions_tenant_result", "lab_result_revisions", ["facility_slug", "result_id"])


def downgrade():
    op.drop_table("lab_result_revisions")
    with op.batch_alter_table("lab_results") as batch_op:
        batch_op.drop_constraint("fk_lab_results_reviewed_by_user_id_users", type_="foreignkey")
        batch_op.drop_constraint("fk_lab_results_entered_by_user_id_users", type_="foreignkey")
        batch_op.drop_column("amendment_reason")
        batch_op.drop_column("revision_number")
        batch_op.drop_column("released_at")
        batch_op.drop_column("reviewed_at")
        batch_op.drop_column("reviewed_by_user_id")
        batch_op.drop_column("entered_by_user_id")
        batch_op.drop_column("status")
