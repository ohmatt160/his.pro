"""add lot-level stock and atomic branch transfers

Revision ID: f72a5d9c1e30
Revises: e61a4c9f3d72
"""

from alembic import op
import sqlalchemy as sa


revision = "f72a5d9c1e30"
down_revision = "e61a4c9f3d72"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "inventory_lots",
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("facility_slug", sa.String(100), nullable=False),
        sa.Column("branch_id", sa.String(36), nullable=True),
        sa.Column("inventory_id", sa.String(36), nullable=False),
        sa.Column("lot_number", sa.String(100), nullable=False),
        sa.Column("expiry_date", sa.Date(), nullable=True),
        sa.Column("quantity_received", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("quantity_on_hand", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unit_cost", sa.Numeric(10, 2), nullable=False, server_default="0"),
        sa.Column("supplier_id", sa.String(36), nullable=True),
        sa.Column("received_at", sa.DateTime(), nullable=False),
        sa.Column("created_by_user_id", sa.String(36), nullable=True),
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("quantity_received >= 0", name="ck_inventory_lot_received_nonnegative"),
        sa.CheckConstraint(
            "quantity_on_hand >= 0 AND quantity_on_hand <= quantity_received",
            name="ck_inventory_lot_on_hand_bounds",
        ),
        sa.CheckConstraint("length(trim(lot_number)) > 0", name="ck_inventory_lot_number"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"]),
        sa.ForeignKeyConstraint(["facility_slug"], ["facilities.slug"]),
        sa.ForeignKeyConstraint(["branch_id"], ["branches.id"]),
        sa.ForeignKeyConstraint(["inventory_id"], ["inventory.id"]),
        sa.ForeignKeyConstraint(["supplier_id"], ["suppliers.id"]),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("facility_id", "inventory_id", "lot_number", name="uq_inventory_lot_location_number"),
    )
    op.create_index("idx_inventory_lots_tenant_expiry", "inventory_lots", ["facility_id", "branch_id", "expiry_date"])
    op.create_index("idx_inventory_lots_tenant_item_expiry", "inventory_lots", ["facility_id", "inventory_id", "expiry_date"])

    op.execute(
        "INSERT INTO inventory_lots "
        "(id, facility_id, facility_slug, branch_id, inventory_id, lot_number, expiry_date, "
        "quantity_received, quantity_on_hand, unit_cost, supplier_id, received_at, created_at, updated_at) "
        "SELECT inventory.id, COALESCE(inventory.facility_id, facilities.id), inventory.facility_slug, "
        "inventory.branch_id, inventory.id, 'OPENING', inventory.expiry_date, "
        "inventory.current_stock, inventory.current_stock, COALESCE(inventory.unit_cost, 0), inventory.supplier_id, "
        "COALESCE(inventory.created_at, CURRENT_TIMESTAMP), inventory.created_at, inventory.updated_at "
        "FROM inventory JOIN facilities ON facilities.slug = inventory.facility_slug "
        "WHERE inventory.current_stock > 0"
    )

    op.create_table(
        "inventory_transfers",
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("facility_slug", sa.String(100), nullable=False),
        sa.Column("source_branch_id", sa.String(36), nullable=True),
        sa.Column("destination_branch_id", sa.String(36), nullable=True),
        sa.Column("source_inventory_id", sa.String(36), nullable=False),
        sa.Column("destination_inventory_id", sa.String(36), nullable=False),
        sa.Column("source_lot_id", sa.String(36), nullable=False),
        sa.Column("destination_lot_id", sa.String(36), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("actor_user_id", sa.String(36), nullable=False),
        sa.Column("idempotency_key", sa.String(200), nullable=False),
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("quantity > 0", name="ck_inventory_transfer_quantity_positive"),
        sa.CheckConstraint(
            "(source_branch_id IS NULL AND destination_branch_id IS NOT NULL) OR "
            "(source_branch_id IS NOT NULL AND destination_branch_id IS NULL) OR "
            "source_branch_id <> destination_branch_id",
            name="ck_inventory_transfer_distinct_locations",
        ),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"]),
        sa.ForeignKeyConstraint(["facility_slug"], ["facilities.slug"]),
        sa.ForeignKeyConstraint(["source_branch_id"], ["branches.id"]),
        sa.ForeignKeyConstraint(["destination_branch_id"], ["branches.id"]),
        sa.ForeignKeyConstraint(["source_inventory_id"], ["inventory.id"]),
        sa.ForeignKeyConstraint(["destination_inventory_id"], ["inventory.id"]),
        sa.ForeignKeyConstraint(["source_lot_id"], ["inventory_lots.id"]),
        sa.ForeignKeyConstraint(["destination_lot_id"], ["inventory_lots.id"]),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("facility_id", "idempotency_key", name="uq_inventory_transfer_idempotency"),
    )
    op.create_index("idx_inventory_transfers_tenant_source_time", "inventory_transfers", ["facility_id", "source_branch_id", "created_at"])
    op.create_index("idx_inventory_transfers_tenant_destination_time", "inventory_transfers", ["facility_id", "destination_branch_id", "created_at"])

    with op.batch_alter_table("inventory_movements") as batch_op:
        batch_op.add_column(sa.Column("lot_id", sa.String(36), nullable=True))
        batch_op.add_column(sa.Column("transfer_id", sa.String(36), nullable=True))
        batch_op.create_foreign_key("fk_inventory_movements_lot_id_inventory_lots", "inventory_lots", ["lot_id"], ["id"])
        batch_op.create_foreign_key("fk_inventory_movements_transfer_id_inventory_transfers", "inventory_transfers", ["transfer_id"], ["id"])
        batch_op.create_index("idx_inventory_movements_tenant_lot_time", ["facility_id", "lot_id", "created_at"])


def downgrade():
    with op.batch_alter_table("inventory_movements") as batch_op:
        batch_op.drop_index("idx_inventory_movements_tenant_lot_time")
        batch_op.drop_constraint("fk_inventory_movements_transfer_id_inventory_transfers", type_="foreignkey")
        batch_op.drop_constraint("fk_inventory_movements_lot_id_inventory_lots", type_="foreignkey")
        batch_op.drop_column("transfer_id")
        batch_op.drop_column("lot_id")
    op.drop_table("inventory_transfers")
    op.drop_table("inventory_lots")
