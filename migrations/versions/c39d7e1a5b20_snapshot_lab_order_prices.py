"""snapshot diagnostic price when an order is created

Revision ID: c39d7e1a5b20
Revises: b28f6c4a9d10
"""

from alembic import op
import sqlalchemy as sa


revision = "c39d7e1a5b20"
down_revision = "b28f6c4a9d10"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("lab_orders", sa.Column("price_snapshot", sa.Numeric(10, 2), nullable=True))
    op.add_column("lab_orders", sa.Column("currency_snapshot", sa.String(length=3), nullable=True))


def downgrade():
    op.drop_column("lab_orders", "currency_snapshot")
    op.drop_column("lab_orders", "price_snapshot")
