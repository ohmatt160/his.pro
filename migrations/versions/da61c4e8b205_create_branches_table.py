"""create tenant-scoped branches table before branch foreign keys"""

from alembic import op
import sqlalchemy as sa


revision = "da61c4e8b205"
down_revision = "d5a1c8e7f420"
branch_labels = None
depends_on = None


def upgrade():
    if "branches" in sa.inspect(op.get_bind()).get_table_names():
        return

    op.create_table(
        "branches",
        sa.Column("facility_id", sa.String(length=36), nullable=False),
        sa.Column("facility_slug", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("location", sa.Text(), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("phone", sa.String(length=30), nullable=True),
        sa.Column("email", sa.String(length=120), nullable=True),
        sa.Column("modules", sa.JSON(), nullable=True),
        sa.Column("settings", sa.JSON(), nullable=True),
        sa.Column("is_public", sa.Boolean(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"]),
        sa.ForeignKeyConstraint(["facility_slug"], ["facilities.slug"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("facility_slug", "slug", name="uq_branch_facility_slug"),
    )
    op.create_index("ix_branches_facility_id", "branches", ["facility_id"])
    op.create_index("ix_branches_facility_slug", "branches", ["facility_slug"])
    op.create_index("ix_branches_slug", "branches", ["slug"])


def downgrade():
    # Runtime schema initialization may have created this table before Alembic
    # ran; preserve it on downgrade rather than risk deleting live branch data.
    pass
