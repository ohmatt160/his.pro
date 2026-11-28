"""require independent review before radiology report release

Revision ID: e61a4c9f3d72
Revises: d59f3a1b7c22
"""

from alembic import op
import sqlalchemy as sa


revision = "e61a4c9f3d72"
down_revision = "d59f3a1b7c22"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("radiology_orders") as batch_op:
        batch_op.add_column(sa.Column("report_status", sa.String(24), nullable=False, server_default="NONE"))
        batch_op.add_column(sa.Column("report_entered_by_user_id", sa.String(36), nullable=True))
        batch_op.add_column(sa.Column("report_reviewed_by_user_id", sa.String(36), nullable=True))
        batch_op.add_column(sa.Column("report_reviewed_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("report_revision_number", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("report_amendment_reason", sa.Text(), nullable=True))
        batch_op.create_foreign_key(
            "fk_radiology_orders_report_entered_by_users",
            "users",
            ["report_entered_by_user_id"],
            ["id"],
        )
        batch_op.create_foreign_key(
            "fk_radiology_orders_report_reviewed_by_users",
            "users",
            ["report_reviewed_by_user_id"],
            ["id"],
        )

    op.execute(
        "UPDATE radiology_orders SET report_status = CASE "
        "WHEN report IS NULL OR length(trim(report)) = 0 THEN 'NONE' ELSE 'RELEASED' END, "
        "report_revision_number = CASE "
        "WHEN report IS NULL OR length(trim(report)) = 0 THEN 0 ELSE 1 END"
    )

    op.create_table(
        "radiology_report_revisions",
        sa.Column("order_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("facility_slug", sa.String(100), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("report", sa.Text(), nullable=False),
        sa.Column("amendment_reason", sa.Text(), nullable=True),
        sa.Column("entered_by_user_id", sa.String(36), nullable=True),
        sa.Column("released_by_user_id", sa.String(36), nullable=True),
        sa.Column("released_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["order_id"], ["radiology_orders.id"]),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"]),
        sa.ForeignKeyConstraint(["facility_slug"], ["facilities.slug"]),
        sa.ForeignKeyConstraint(["entered_by_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["released_by_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("order_id", "revision_number", name="uq_radiology_report_revision_version"),
    )
    op.create_index(
        "idx_radiology_report_revision_tenant_order",
        "radiology_report_revisions",
        ["facility_slug", "order_id"],
    )


def downgrade():
    op.drop_table("radiology_report_revisions")
    with op.batch_alter_table("radiology_orders") as batch_op:
        batch_op.drop_constraint("fk_radiology_orders_report_reviewed_by_users", type_="foreignkey")
        batch_op.drop_constraint("fk_radiology_orders_report_entered_by_users", type_="foreignkey")
        batch_op.drop_column("report_revision_number")
        batch_op.drop_column("report_amendment_reason")
        batch_op.drop_column("report_reviewed_at")
        batch_op.drop_column("report_reviewed_by_user_id")
        batch_op.drop_column("report_entered_by_user_id")
        batch_op.drop_column("report_status")
