import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.extensions import Base, db_session
from app.models.branch import Branch
from app.models.audit_log import AuditLog
from app.models.facility import Facility
from app.models.inventory import Inventory, InventoryMovement, InventoryLot, InventoryTransfer
from app.models.user import User
from app.models.write_idempotency import WriteIdempotencyRecord
from app.routes.inventory import get_inventory_items, get_inventory_movements, update_stock, transfer_inventory_lot, reconcile_inventory_lot
from app.schemas.inventory import StockUpdate, InventoryTransferCreate, InventoryLotReconcile
from fastapi import Response


def run_immediate(coroutine):
    try:
        coroutine.send(None)
    except StopIteration as completed:
        return completed.value
    raise AssertionError("Expected this database-only route coroutine to complete synchronously")


class InventoryLedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.engine = create_engine(f"sqlite:///{os.path.join(cls.temp_dir.name, 'inventory-ledger.db')}")
        Base.metadata.create_all(bind=cls.engine)
        cls.original_factory = db_session.session_factory
        db_session.remove()
        db_session.configure(bind=cls.engine)

    @classmethod
    def tearDownClass(cls):
        db_session.remove()
        db_session.configure(bind=cls.original_factory.kw["bind"])
        cls.engine.dispose()
        cls.temp_dir.cleanup()

    def setUp(self):
        for model in (InventoryMovement, InventoryTransfer, InventoryLot, Inventory, WriteIdempotencyRecord, AuditLog, Branch, User, Facility):
            db_session.query(model).delete()
        facility = Facility(
            id="inventory-facility", name="Inventory Test", type="hospital",
            slug="inventory-test", canonical_subdomain="inventory-test", is_active=True,
        )
        branch_a = Branch(
            id="inventory-branch-a", facility_id=facility.id, facility_slug=facility.slug,
            name="Branch A", slug="branch-a", is_active=True,
        )
        branch_b = Branch(
            id="inventory-branch-b", facility_id=facility.id, facility_slug=facility.slug,
            name="Branch B", slug="branch-b", is_active=True,
        )
        staff = User(
            id="inventory-staff", username="inventory-staff", email="staff@inventory.test",
            password_hash="unused", role="STORE_KEEPER", facility_id=facility.id,
            facility_slug=facility.slug, branch_id=branch_a.id, is_active=True,
        )
        item_a = Inventory(
            id="inventory-item-a", facility_id=facility.id, facility_slug=facility.slug,
            branch_id=branch_a.id, name="Gloves", sku="GLOVE-A", category="supplies",
            unit="box", current_stock=4, unit_cost=10, is_active=True,
        )
        item_b = Inventory(
            id="inventory-item-b", facility_id=facility.id, facility_slug=facility.slug,
            branch_id=branch_b.id, name="Masks", sku="MASK-B", category="supplies",
            unit="box", current_stock=9, unit_cost=20, is_active=True,
        )
        db_session.add_all([facility, branch_a, branch_b, staff, item_a, item_b])
        db_session.commit()
        self.facility, self.staff, self.item_a, self.item_b = facility, staff, item_a, item_b

    def test_branch_scope_and_stock_ledger_are_atomic_and_idempotent(self):
        visible = run_immediate(get_inventory_items(
            page=1, per_page=100, facility_slug=None, category=None, search=None,
            branch_id=None, current_user=self.staff, db=db_session,
        ))
        self.assertEqual([item.id for item in visible], [self.item_a.id])

        data = StockUpdate(adjustment_type="addition", current_stock=3, reason="Receiving delivery")
        with patch("app.routes.inventory.publish_tenant_event"):
            first = run_immediate(update_stock(
                self.item_a.id, data, "inventory-ledger-write-0001", self.staff, db_session,
            ))
            replay = run_immediate(update_stock(
                self.item_a.id, data, "inventory-ledger-write-0001", self.staff, db_session,
            ))
        self.assertEqual(first.current_stock, 7)
        self.assertEqual(replay.current_stock, 7)
        movement = db_session.query(InventoryMovement).filter_by(inventory_id=self.item_a.id).one()
        self.assertEqual((movement.quantity_before, movement.quantity_delta, movement.quantity_after), (4, 3, 7))
        self.assertEqual(movement.reason, "Receiving delivery")

        movements = run_immediate(get_inventory_movements(
            inventory_id=None, branch_id=None, page=1, per_page=50,
            current_user=self.staff, db=db_session,
        ))
        self.assertEqual([row.inventory_id for row in movements], [self.item_a.id])

    def test_non_admin_without_branch_assignment_fails_closed(self):
        self.staff.branch_id = None
        db_session.commit()
        with self.assertRaises(HTTPException) as raised:
            run_immediate(get_inventory_items(
                page=1, per_page=20, facility_slug=None, category=None, search=None,
                branch_id=None, current_user=self.staff, db=db_session,
            ))
        self.assertEqual(raised.exception.status_code, 403)

    def test_admin_branch_transfer_moves_lot_and_replays_idempotently(self):
        admin = User(
            id="inventory-admin", username="inventory-admin", email="admin@inventory.test",
            password_hash="unused", role="ADMIN", facility_id=self.facility.id,
            facility_slug=self.facility.slug, is_active=True,
        )
        destination = Inventory(
            id="inventory-item-a-branch-b", facility_id=self.facility.id,
            facility_slug=self.facility.slug, branch_id="inventory-branch-b",
            name="Gloves", sku="GLOVE-A", category="supplies", unit="box",
            current_stock=2, unit_cost=10, is_active=True,
        )
        db_session.add_all([admin, destination])
        db_session.commit()
        data = InventoryTransferCreate(
            source_inventory_id=self.item_a.id,
            destination_inventory_id=destination.id,
            source_lot_id="opening-lot-does-not-exist-yet",
            quantity=2,
            reason="Urgent branch restock",
        )
        # The first request lazily creates the opening lot, so obtain its stable id first.
        from app.routes.inventory import _ensure_inventory_lot_balance
        _ensure_inventory_lot_balance(db_session, self.item_a, admin)
        lot = db_session.query(InventoryLot).filter_by(inventory_id=self.item_a.id).one()
        data = data.model_copy(update={"source_lot_id": lot.id})
        with patch("app.routes.inventory.publish_tenant_event"):
            first = run_immediate(transfer_inventory_lot(
                data, Response(), "inventory-transfer-test-0001", admin, db_session,
            ))
            replay_response = Response()
            replay = run_immediate(transfer_inventory_lot(
                data, replay_response, "inventory-transfer-test-0001", admin, db_session,
            ))
        db_session.refresh(self.item_a)
        db_session.refresh(destination)
        self.assertEqual((self.item_a.current_stock, destination.current_stock), (2, 4))
        self.assertEqual((lot.quantity_on_hand,), (2,))
        self.assertEqual(first.id, replay.id)
        self.assertEqual(replay_response.status_code, 200)
        self.assertEqual(db_session.query(InventoryMovement).filter(InventoryMovement.transfer_id == first.id).count(), 2)

    def test_lot_count_reconciliation_is_audited_and_idempotent(self):
        from app.routes.inventory import _ensure_inventory_lot_balance
        _ensure_inventory_lot_balance(db_session, self.item_a, self.staff)
        lot = db_session.query(InventoryLot).filter_by(inventory_id=self.item_a.id).one()
        data = InventoryLotReconcile(counted_quantity=3, reason="Cycle count shelf A-4")
        with patch("app.routes.inventory.publish_tenant_event"):
            first = run_immediate(reconcile_inventory_lot(
                lot.id, data, "inventory-count-test-0001", self.staff, db_session,
            ))
            replay = run_immediate(reconcile_inventory_lot(
                lot.id, data, "inventory-count-test-0001", self.staff, db_session,
            ))
        db_session.refresh(self.item_a)
        self.assertEqual((first.quantity_on_hand, replay.quantity_on_hand), (3, 3))
        self.assertEqual(self.item_a.current_stock, 3)
        movement = db_session.query(InventoryMovement).filter_by(lot_id=lot.id).one()
        self.assertEqual((movement.movement_type, movement.quantity_delta, movement.quantity_after), ("STOCK_COUNT", -1, 3))
        audit = db_session.query(AuditLog).filter_by(action="inventory.lot.reconciled", resource_id=lot.id).one()
        self.assertEqual(audit.details["system_quantity"], 4)
        self.assertEqual(audit.details["counted_quantity"], 3)


if __name__ == "__main__":
    unittest.main()
