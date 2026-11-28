from datetime import datetime
from decimal import Decimal
from sqlalchemy import CheckConstraint, Column, String, Integer, Date, Numeric, Boolean, DateTime, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import relationship
from app.models.base_model import BaseModel


class Inventory(BaseModel):
    """Inventory model for managing medical supplies and medications"""
    __tablename__ = 'inventory'
    __table_args__ = (
        Index('idx_inventory_facility_active', 'facility_slug', 'is_active'),
        Index('idx_inventory_facility_category_active', 'facility_slug', 'category', 'is_active'),
        Index('idx_inventory_facility_sku', 'facility_slug', 'sku'),
        Index(
            'uq_inventory_active_facility_sku',
            'facility_slug',
            'sku',
            unique=True,
            postgresql_where=text('is_active = true AND branch_id IS NULL'),
            sqlite_where=text('is_active = 1 AND branch_id IS NULL'),
        ),
        Index(
            'uq_inventory_active_branch_sku',
            'facility_slug',
            'branch_id',
            'sku',
            unique=True,
            postgresql_where=text('is_active = true AND branch_id IS NOT NULL'),
            sqlite_where=text('is_active = 1 AND branch_id IS NOT NULL'),
        ),
    )

    facility_id = Column(String(36), ForeignKey('facilities.id'), nullable=True, index=True)
    facility_slug = Column(String(100), ForeignKey('facilities.slug'), nullable=False, index=True)
    branch_id = Column(String(36), ForeignKey('branches.id'), nullable=True, index=True)
    name = Column(String(200), nullable=False)
    sku = Column(String(100), nullable=False)
    category = Column(String(50), nullable=False)  # medication/supplies/equipment
    unit = Column(String(50), nullable=False)  # e.g., tablet, vial, piece
    reorder_level = Column(Integer, default=0)
    reorder_quantity = Column(Integer, default=0)
    current_stock = Column(Integer, default=0)
    expiry_date = Column(Date, nullable=True)
    supplier_id = Column(String(36), ForeignKey('suppliers.id'), nullable=True)
    unit_cost = Column(Numeric(10, 2), default=Decimal('0.00'))
    is_active = Column(Boolean, default=True)

    # Relationships
    supplier = relationship('Supplier', backref='inventory_items', lazy=True)

    # Categories
    CATEGORIES = ['medication', 'supplies', 'equipment']

    @property
    def needs_reorder(self):
        return (self.current_stock or 0) <= (self.reorder_level or 0)

    def to_dict(self):
        """Convert to dictionary"""
        data = super().to_dict()
        # Convert Decimal to float for JSON serialization
        if data.get('unit_cost'):
            data['unit_cost'] = float(data['unit_cost'])
        return data


class InventoryMovement(BaseModel):
    """Append-only stock ledger; on-hand quantity is reconciled from movements."""
    __tablename__ = 'inventory_movements'
    __table_args__ = (
        CheckConstraint('quantity_before + quantity_delta = quantity_after', name='ck_inventory_movement_balance'),
        CheckConstraint('quantity_before >= 0 AND quantity_after >= 0', name='ck_inventory_movement_nonnegative'),
        CheckConstraint("length(trim(reason)) > 0", name='ck_inventory_movement_reason'),
        Index('idx_inventory_movements_tenant_item_time', 'facility_id', 'inventory_id', 'created_at'),
        Index('idx_inventory_movements_tenant_branch_time', 'facility_id', 'branch_id', 'created_at'),
        Index('uq_inventory_movements_idempotency', 'facility_id', 'idempotency_key', unique=True),
        Index('idx_inventory_movements_tenant_lot_time', 'facility_id', 'lot_id', 'created_at'),
    )

    facility_id = Column(String(36), ForeignKey('facilities.id'), nullable=False)
    facility_slug = Column(String(100), ForeignKey('facilities.slug'), nullable=False)
    branch_id = Column(String(36), ForeignKey('branches.id'), nullable=True)
    inventory_id = Column(String(36), ForeignKey('inventory.id'), nullable=False)
    lot_id = Column(String(36), ForeignKey('inventory_lots.id'), nullable=True)
    transfer_id = Column(String(36), ForeignKey('inventory_transfers.id'), nullable=True)
    actor_user_id = Column(String(36), ForeignKey('users.id'), nullable=True)
    movement_type = Column(String(32), nullable=False)
    quantity_delta = Column(Integer, nullable=False)
    quantity_before = Column(Integer, nullable=False)
    quantity_after = Column(Integer, nullable=False)
    unit_cost = Column(Numeric(10, 2), nullable=True)
    reason = Column(String(500), nullable=False)
    reference = Column(String(100), nullable=True)
    idempotency_key = Column(String(200), nullable=False)


class InventoryLot(BaseModel):
    """Tenant- and location-owned batch quantity with its own expiry and cost."""
    __tablename__ = 'inventory_lots'
    __table_args__ = (
        CheckConstraint('quantity_received >= 0', name='ck_inventory_lot_received_nonnegative'),
        CheckConstraint('quantity_on_hand >= 0 AND quantity_on_hand <= quantity_received', name='ck_inventory_lot_on_hand_bounds'),
        CheckConstraint("length(trim(lot_number)) > 0", name='ck_inventory_lot_number'),
        UniqueConstraint('facility_id', 'inventory_id', 'lot_number', name='uq_inventory_lot_location_number'),
        Index('idx_inventory_lots_tenant_expiry', 'facility_id', 'branch_id', 'expiry_date'),
        Index('idx_inventory_lots_tenant_item_expiry', 'facility_id', 'inventory_id', 'expiry_date'),
    )

    facility_id = Column(String(36), ForeignKey('facilities.id'), nullable=False)
    facility_slug = Column(String(100), ForeignKey('facilities.slug'), nullable=False)
    branch_id = Column(String(36), ForeignKey('branches.id'), nullable=True)
    inventory_id = Column(String(36), ForeignKey('inventory.id'), nullable=False)
    lot_number = Column(String(100), nullable=False)
    expiry_date = Column(Date, nullable=True)
    quantity_received = Column(Integer, nullable=False, default=0)
    quantity_on_hand = Column(Integer, nullable=False, default=0)
    unit_cost = Column(Numeric(10, 2), nullable=False, default=0)
    supplier_id = Column(String(36), ForeignKey('suppliers.id'), nullable=True)
    received_at = Column(DateTime, nullable=False)
    created_by_user_id = Column(String(36), ForeignKey('users.id'), nullable=True)


class InventoryTransfer(BaseModel):
    """Atomic, same-tenant movement of a lot between two stock locations."""
    __tablename__ = 'inventory_transfers'
    __table_args__ = (
        CheckConstraint('quantity > 0', name='ck_inventory_transfer_quantity_positive'),
        CheckConstraint(
            "(source_branch_id IS NULL AND destination_branch_id IS NOT NULL) OR "
            "(source_branch_id IS NOT NULL AND destination_branch_id IS NULL) OR "
            "source_branch_id <> destination_branch_id",
            name='ck_inventory_transfer_distinct_locations',
        ),
        UniqueConstraint('facility_id', 'idempotency_key', name='uq_inventory_transfer_idempotency'),
        Index('idx_inventory_transfers_tenant_source_time', 'facility_id', 'source_branch_id', 'created_at'),
        Index('idx_inventory_transfers_tenant_destination_time', 'facility_id', 'destination_branch_id', 'created_at'),
    )

    facility_id = Column(String(36), ForeignKey('facilities.id'), nullable=False)
    facility_slug = Column(String(100), ForeignKey('facilities.slug'), nullable=False)
    source_branch_id = Column(String(36), ForeignKey('branches.id'), nullable=True)
    destination_branch_id = Column(String(36), ForeignKey('branches.id'), nullable=True)
    source_inventory_id = Column(String(36), ForeignKey('inventory.id'), nullable=False)
    destination_inventory_id = Column(String(36), ForeignKey('inventory.id'), nullable=False)
    source_lot_id = Column(String(36), ForeignKey('inventory_lots.id'), nullable=False)
    destination_lot_id = Column(String(36), ForeignKey('inventory_lots.id'), nullable=False)
    quantity = Column(Integer, nullable=False)
    reason = Column(String(500), nullable=False)
    actor_user_id = Column(String(36), ForeignKey('users.id'), nullable=False)
    idempotency_key = Column(String(200), nullable=False)
