"""add durable hosted-payment attempts and provider transaction uniqueness

Revision ID: a17d9c4e2b63
Revises: d5a1c8e7f420
"""

from alembic import op
import sqlalchemy as sa


revision = "a17d9c4e2b63"
down_revision = "da61c4e8b205"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("invoices") as batch_op:
        batch_op.add_column(sa.Column("currency", sa.String(length=3), server_default="NGN", nullable=False))
    with op.batch_alter_table("payments") as batch_op:
        batch_op.add_column(sa.Column("provider", sa.String(length=32), server_default="MANUAL", nullable=False))
        batch_op.add_column(sa.Column("provider_transaction_id", sa.String(length=100), nullable=True))
    op.create_index("uq_payments_provider_transaction", "payments", ["provider_transaction_id"], unique=True)

    op.create_table(
        "payment_attempts",
        sa.Column("facility_id", sa.String(length=36), nullable=False),
        sa.Column("facility_slug", sa.String(length=100), nullable=False),
        sa.Column("branch_id", sa.String(length=36), nullable=True),
        sa.Column("invoice_id", sa.String(length=36), nullable=False),
        sa.Column("requested_by_user_id", sa.String(length=36), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("tx_ref", sa.String(length=80), nullable=False),
        sa.Column("amount", sa.Numeric(10, 2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="INITIATING", nullable=False),
        sa.Column("checkout_url", sa.Text(), nullable=True),
        sa.Column("provider_transaction_id", sa.String(length=100), nullable=True),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["branch_id"], ["branches.id"]),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"]),
        sa.ForeignKeyConstraint(["facility_slug"], ["facilities.slug"]),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.id"]),
        sa.ForeignKeyConstraint(["requested_by_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_payment_attempts_tx_ref", "payment_attempts", ["tx_ref"], unique=True)
    op.create_index("uq_payment_attempts_idempotency", "payment_attempts", ["facility_id", "idempotency_key"], unique=True)
    op.create_index("uq_payment_attempts_provider_transaction", "payment_attempts", ["provider_transaction_id"], unique=True)
    op.create_index("idx_payment_attempts_facility_invoice", "payment_attempts", ["facility_id", "invoice_id"])


def downgrade():
    op.drop_table("payment_attempts")
    op.drop_index("uq_payments_provider_transaction", table_name="payments")
    with op.batch_alter_table("payments") as batch_op:
        batch_op.drop_column("provider_transaction_id")
        batch_op.drop_column("provider")
    with op.batch_alter_table("invoices") as batch_op:
        batch_op.drop_column("currency")
