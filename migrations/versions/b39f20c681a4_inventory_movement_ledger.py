"""introduce branch-scoped append-only inventory movements

Revision ID: b39f20c681a4
Revises: a27c5e8b1d64
"""

from datetime import datetime
import uuid

from alembic import op
import sqlalchemy as sa


revision = "b39f20c681a4"
down_revision = "a27c5e8b1d64"
branch_labels = None
depends_on = None


def _has_foreign_key(inspector, table_name, column_name, referred_table):
    return any(
        fk.get("constrained_columns") == [column_name]
        and fk.get("referred_table") == referred_table
        and fk.get("referred_columns") == ["id"]
        for fk in inspector.get_foreign_keys(table_name)
    )


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    inventory_columns = {column["name"] for column in inspector.get_columns("inventory")}
    inventory_indexes = {index["name"] for index in inspector.get_indexes("inventory")}
    has_facility_fk = _has_foreign_key(inspector, "inventory", "facility_id", "facilities")
    has_branch_fk = _has_foreign_key(inspector, "inventory", "branch_id", "branches")

    with op.batch_alter_table("inventory") as batch_op:
        if "facility_id" not in inventory_columns:
            batch_op.add_column(sa.Column("facility_id", sa.String(length=36), nullable=True))
        if "branch_id" not in inventory_columns:
            batch_op.add_column(sa.Column("branch_id", sa.String(length=36), nullable=True))
        if not has_facility_fk:
            batch_op.create_foreign_key("fk_inventory_facility_id_facilities", "facilities", ["facility_id"], ["id"])
        if not has_branch_fk:
            batch_op.create_foreign_key("fk_inventory_branch_id_branches", "branches", ["branch_id"], ["id"])

    if "ix_inventory_facility_id" not in inventory_indexes:
        op.create_index("ix_inventory_facility_id", "inventory", ["facility_id"])

    op.execute(sa.text(
        "UPDATE inventory SET facility_id = (SELECT facilities.id FROM facilities "
        "WHERE facilities.slug = inventory.facility_slug) WHERE facility_id IS NULL"
    ))
    # A single-branch facility has an unambiguous stock owner. Legacy inventory
    # at multi-branch facilities remains facility-level and admin-only until assigned.
    op.execute(sa.text(
        "UPDATE inventory SET branch_id = (SELECT MIN(branches.id) FROM branches "
        "WHERE branches.facility_id = inventory.facility_id) "
        "WHERE (SELECT COUNT(*) FROM branches WHERE branches.facility_id = inventory.facility_id) = 1"
    ))

    if "uq_inventory_active_facility_sku" in inventory_indexes:
        op.drop_index("uq_inventory_active_facility_sku", table_name="inventory")
    op.create_index(
        "uq_inventory_active_facility_sku", "inventory", ["facility_slug", "sku"], unique=True,
        postgresql_where=sa.text("is_active = true AND branch_id IS NULL"),
        sqlite_where=sa.text("is_active = 1 AND branch_id IS NULL"),
    )
    if "uq_inventory_active_branch_sku" not in inventory_indexes:
        op.create_index(
            "uq_inventory_active_branch_sku", "inventory", ["facility_slug", "branch_id", "sku"], unique=True,
            postgresql_where=sa.text("is_active = true AND branch_id IS NOT NULL"),
            sqlite_where=sa.text("is_active = 1 AND branch_id IS NOT NULL"),
        )
    if "ix_inventory_branch_id" not in inventory_indexes:
        op.create_index("ix_inventory_branch_id", "inventory", ["branch_id"])

    op.create_table(
        "inventory_movements",
        sa.Column("facility_id", sa.String(length=36), nullable=False),
        sa.Column("facility_slug", sa.String(length=100), nullable=False),
        sa.Column("branch_id", sa.String(length=36), nullable=True),
        sa.Column("inventory_id", sa.String(length=36), nullable=False),
        sa.Column("actor_user_id", sa.String(length=36), nullable=True),
        sa.Column("movement_type", sa.String(length=32), nullable=False),
        sa.Column("quantity_delta", sa.Integer(), nullable=False),
        sa.Column("quantity_before", sa.Integer(), nullable=False),
        sa.Column("quantity_after", sa.Integer(), nullable=False),
        sa.Column("unit_cost", sa.Numeric(10, 2), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("reference", sa.String(length=100), nullable=True),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("quantity_before + quantity_delta = quantity_after", name="ck_inventory_movement_balance"),
        sa.CheckConstraint("quantity_before >= 0 AND quantity_after >= 0", name="ck_inventory_movement_nonnegative"),
        sa.CheckConstraint("length(trim(reason)) > 0", name="ck_inventory_movement_reason"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["branch_id"], ["branches.id"]),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"]),
        sa.ForeignKeyConstraint(["facility_slug"], ["facilities.slug"]),
        sa.ForeignKeyConstraint(["inventory_id"], ["inventory.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_inventory_movements_tenant_item_time", "inventory_movements", ["facility_id", "inventory_id", "created_at"])
    op.create_index("idx_inventory_movements_tenant_branch_time", "inventory_movements", ["facility_id", "branch_id", "created_at"])
    op.create_index("uq_inventory_movements_idempotency", "inventory_movements", ["facility_id", "idempotency_key"], unique=True)

    connection = op.get_bind()
    inventory_table = sa.table(
        "inventory",
        sa.column("id", sa.String),
        sa.column("facility_id", sa.String),
        sa.column("facility_slug", sa.String),
        sa.column("branch_id", sa.String),
        sa.column("current_stock", sa.Integer),
        sa.column("unit_cost", sa.Numeric),
    )
    movement_table = sa.table(
        "inventory_movements",
        sa.column("facility_id", sa.String), sa.column("facility_slug", sa.String),
        sa.column("branch_id", sa.String), sa.column("inventory_id", sa.String),
        sa.column("actor_user_id", sa.String), sa.column("movement_type", sa.String),
        sa.column("quantity_delta", sa.Integer), sa.column("quantity_before", sa.Integer),
        sa.column("quantity_after", sa.Integer), sa.column("unit_cost", sa.Numeric),
        sa.column("reason", sa.String), sa.column("reference", sa.String),
        sa.column("idempotency_key", sa.String), sa.column("id", sa.String),
        sa.column("created_at", sa.DateTime), sa.column("updated_at", sa.DateTime),
    )
    # Scope streaming to this SELECT; connection-level options can affect later DDL.
    legacy_rows = connection.execute(
        sa.select(
            inventory_table.c.id,
            inventory_table.c.facility_id,
            inventory_table.c.facility_slug,
            inventory_table.c.branch_id,
            inventory_table.c.current_stock,
            inventory_table.c.unit_cost,
        ).execution_options(stream_results=True)
    )
    now = datetime.utcnow()
    try:
        for rows in legacy_rows.partitions(500):
            movements = []
            for row in rows:
                stock = int(row.current_stock or 0)
                movements.append({
                    "facility_id": row.facility_id,
                    "facility_slug": row.facility_slug,
                    "branch_id": row.branch_id,
                    "inventory_id": row.id,
                    "actor_user_id": None,
                    "movement_type": "MIGRATION_OPENING",
                    "quantity_delta": stock,
                    "quantity_before": 0,
                    "quantity_after": stock,
                    "unit_cost": row.unit_cost,
                    "reason": "Opening balance carried forward from legacy stock",
                    "reference": None,
                    "idempotency_key": f"migration:opening:{row.id}",
                    "id": str(uuid.uuid4()),
                    "created_at": now,
                    "updated_at": now,
                })
            if movements:
                connection.execute(movement_table.insert(), movements)
    finally:
        legacy_rows.close()

    if connection.dialect.name == "postgresql":
        op.execute(sa.text("""
            CREATE FUNCTION reject_inventory_movement_mutation() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'inventory movement history is append-only';
            END;
            $$ LANGUAGE plpgsql
        """))
        op.execute(sa.text("""
            CREATE TRIGGER trg_inventory_movements_immutable
            BEFORE UPDATE OR DELETE ON inventory_movements
            FOR EACH ROW EXECUTE FUNCTION reject_inventory_movement_mutation()
        """))
    elif connection.dialect.name == "sqlite":
        op.execute(sa.text("""
            CREATE TRIGGER trg_inventory_movements_no_update
            BEFORE UPDATE ON inventory_movements
            BEGIN SELECT RAISE(ABORT, 'inventory movement history is append-only'); END
        """))
        op.execute(sa.text("""
            CREATE TRIGGER trg_inventory_movements_no_delete
            BEFORE DELETE ON inventory_movements
            BEGIN SELECT RAISE(ABORT, 'inventory movement history is append-only'); END
        """))


def downgrade():
    connection = op.get_bind()
    if connection.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_inventory_movements_immutable ON inventory_movements")
        op.execute("DROP FUNCTION IF EXISTS reject_inventory_movement_mutation()")
    elif connection.dialect.name == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS trg_inventory_movements_no_update")
        op.execute("DROP TRIGGER IF EXISTS trg_inventory_movements_no_delete")
    op.drop_table("inventory_movements")
    op.drop_index("ix_inventory_branch_id", table_name="inventory")
    op.drop_index("ix_inventory_facility_id", table_name="inventory")
    op.drop_index("uq_inventory_active_branch_sku", table_name="inventory")
    op.drop_index("uq_inventory_active_facility_sku", table_name="inventory")
    op.create_index(
        "uq_inventory_active_facility_sku", "inventory", ["facility_slug", "sku"], unique=True,
        postgresql_where=sa.text("is_active = true"),
        sqlite_where=sa.text("is_active = 1"),
    )
    with op.batch_alter_table("inventory") as batch_op:
        batch_op.drop_constraint("fk_inventory_branch_id_branches", type_="foreignkey")
        batch_op.drop_constraint("fk_inventory_facility_id_facilities", type_="foreignkey")
        batch_op.drop_column("branch_id")
        batch_op.drop_column("facility_id")
