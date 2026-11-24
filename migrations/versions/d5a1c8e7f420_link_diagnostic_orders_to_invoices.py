"""link diagnostic orders to tenant-scoped invoices

Revision ID: d5a1c8e7f420
Revises: c39d7e1a5b20
"""

from alembic import op
import sqlalchemy as sa


revision = "d5a1c8e7f420"
down_revision = "c39d7e1a5b20"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("lab_orders") as batch_op:
        batch_op.add_column(sa.Column("invoice_id", sa.String(length=36), nullable=True))
        batch_op.create_foreign_key(
            "fk_lab_orders_invoice_id_invoices",
            "invoices",
            ["invoice_id"],
            ["id"],
        )
    op.create_index("uq_lab_orders_invoice_id", "lab_orders", ["invoice_id"], unique=True)


def downgrade():
    op.drop_index("uq_lab_orders_invoice_id", table_name="lab_orders")
    with op.batch_alter_table("lab_orders") as batch_op:
        batch_op.drop_constraint("fk_lab_orders_invoice_id_invoices", type_="foreignkey")
        batch_op.drop_column("invoice_id")
