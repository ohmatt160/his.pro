"""
Inventory Routes - FastAPI Version
Converted from Flask-RESTx inventory_resource.py
"""

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status, Query
from sqlalchemy.orm import Session, joinedload
from sqlalchemy.exc import IntegrityError
from sqlalchemy import or_, case
from pydantic import BaseModel, Field
from decimal import Decimal
from datetime import datetime, date
from typing import Optional, List
import uuid
import logging

from app.extensions import get_db, db_session
from app.schemas.inventory import InventoryResponse, InventoryCreate, InventoryUpdate, StockUpdate, \
    LowStockItemResponse, ReorderRequest, InventoryMovementResponse, InventoryLotResponse, \
    InventoryTransferCreate, InventoryTransferResponse, InventoryLotReconcile
from app.schemas.users import MessageResponse
from app.utils.dependencies import get_current_user, role_required
from app.utils.validators import Validators
from app.models.user import User
from app.models.inventory import Inventory, InventoryMovement, InventoryLot, InventoryTransfer
from app.models.supplier import Supplier
from app.models.branch import Branch
from app.models.facility import Facility
from app.services.realtime_service import publish_tenant_event
from app.services.audit_log_service import AuditLogService
from app.services.write_idempotency_service import WriteIdempotencyService
from app.utils.idempotency import IdempotencyConflictError
from app.utils.branch_scope import tenant_query
from app.models.base_model import utc_now

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/inventory", tags=["inventory"])


def _require_facility(current_user: User) -> str:
    if not current_user.facility_slug:
        raise HTTPException(status_code=400, detail="User is not associated with a facility")
    return current_user.facility_slug


def _facility_id(db: Session, current_user: User, facility_slug: str) -> str:
    facility_id = current_user.facility_id or db.query(Facility.id).filter_by(slug=facility_slug).scalar()
    if not facility_id:
        raise HTTPException(status_code=404, detail="Facility not found")
    return str(facility_id)


def _require_inventory_scope(current_user: User) -> None:
    if (current_user.role or "").upper() != "ADMIN" and not current_user.branch_id:
        raise HTTPException(status_code=403, detail="A branch assignment is required for inventory access")


def _parse_expiry_date(value: Optional[str]):
    if not value:
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%d').date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid expiry_date format. Use YYYY-MM-DD")


def _inventory_response(item: Inventory) -> InventoryResponse:
    return InventoryResponse(
        id=str(item.id),
        facility_slug=item.facility_slug,
        branch_id=str(item.branch_id) if item.branch_id else None,
        name=item.name,
        sku=item.sku,
        category=item.category,
        unit=item.unit,
        reorder_level=item.reorder_level or 0,
        reorder_quantity=item.reorder_quantity or 0,
        current_stock=item.current_stock or 0,
        expiry_date=item.expiry_date.isoformat() if item.expiry_date else None,
        supplier_id=str(item.supplier_id) if item.supplier_id else None,
        unit_cost=float(item.unit_cost) if item.unit_cost else 0.0,
        is_active=item.is_active,
        needs_reorder=item.needs_reorder,
        supplier_name=item.supplier.name if item.supplier else None,
        created_at=item.created_at.isoformat() if item.created_at else "",
        updated_at=item.updated_at.isoformat() if item.updated_at else None
    )


def _lot_response(lot: InventoryLot) -> InventoryLotResponse:
    return InventoryLotResponse(
        id=str(lot.id), inventory_id=str(lot.inventory_id),
        facility_slug=lot.facility_slug,
        branch_id=str(lot.branch_id) if lot.branch_id else None,
        lot_number=lot.lot_number,
        expiry_date=lot.expiry_date.isoformat() if lot.expiry_date else None,
        quantity_received=int(lot.quantity_received or 0),
        quantity_on_hand=int(lot.quantity_on_hand or 0),
        unit_cost=float(lot.unit_cost or 0),
        received_at=lot.received_at.isoformat() if lot.received_at else "",
    )


def _transfer_response(transfer: InventoryTransfer) -> InventoryTransferResponse:
    return InventoryTransferResponse(
        id=str(transfer.id), facility_slug=transfer.facility_slug,
        source_branch_id=str(transfer.source_branch_id) if transfer.source_branch_id else None,
        destination_branch_id=str(transfer.destination_branch_id) if transfer.destination_branch_id else None,
        source_inventory_id=str(transfer.source_inventory_id),
        destination_inventory_id=str(transfer.destination_inventory_id),
        source_lot_id=str(transfer.source_lot_id),
        destination_lot_id=str(transfer.destination_lot_id),
        quantity=int(transfer.quantity), reason=transfer.reason,
        actor_user_id=str(transfer.actor_user_id),
        created_at=transfer.created_at.isoformat() if transfer.created_at else "",
    )


def _ensure_inventory_lot_balance(db: Session, item: Inventory, actor: User) -> None:
    lots = db.query(InventoryLot).filter_by(
        facility_id=item.facility_id, inventory_id=item.id,
    ).with_for_update().all()
    lot_balance = sum(int(lot.quantity_on_hand or 0) for lot in lots)
    stock_balance = int(item.current_stock or 0)
    if lot_balance == stock_balance:
        return
    if lots or stock_balance <= 0:
        raise HTTPException(status_code=409, detail="Inventory lot balance is inconsistent; reconcile before adjusting stock")
    db.add(InventoryLot(
        facility_id=item.facility_id or actor.facility_id,
        facility_slug=item.facility_slug,
        branch_id=item.branch_id,
        inventory_id=item.id,
        lot_number="OPENING",
        expiry_date=item.expiry_date,
        quantity_received=stock_balance,
        quantity_on_hand=stock_balance,
        unit_cost=item.unit_cost or 0,
        supplier_id=item.supplier_id,
        received_at=item.created_at or utc_now(),
        created_by_user_id=str(actor.id),
    ))
    db.flush()


def _receive_inventory_lot(
    db: Session,
    item: Inventory,
    actor: User,
    lot_number: str,
    expiry_date,
    quantity: int,
):
    lot = db.query(InventoryLot).filter_by(
        facility_id=item.facility_id,
        inventory_id=item.id,
        lot_number=lot_number,
    ).with_for_update().first()
    if lot:
        if lot.expiry_date != expiry_date:
            raise HTTPException(status_code=409, detail="This lot number already exists with a different expiry date")
        lot.quantity_received += quantity
        lot.quantity_on_hand += quantity
    else:
        lot = InventoryLot(
            facility_id=item.facility_id or actor.facility_id,
            facility_slug=item.facility_slug,
            branch_id=item.branch_id,
            inventory_id=item.id,
            lot_number=lot_number,
            expiry_date=expiry_date,
            quantity_received=quantity,
            quantity_on_hand=quantity,
            unit_cost=item.unit_cost or 0,
            supplier_id=item.supplier_id,
            received_at=utc_now(),
            created_by_user_id=str(actor.id),
        )
        db.add(lot)
        db.flush()
    return lot


def _issue_inventory_lots(
    db: Session,
    item: Inventory,
    quantity: int,
    *,
    allow_expired: bool,
    lot_id: str | None = None,
):
    today = date.today()
    query = db.query(InventoryLot).filter(
        InventoryLot.facility_id == item.facility_id,
        InventoryLot.inventory_id == item.id,
        InventoryLot.quantity_on_hand > 0,
    )
    if not allow_expired:
        query = query.filter(or_(InventoryLot.expiry_date.is_(None), InventoryLot.expiry_date >= today))
    if lot_id:
        query = query.filter(InventoryLot.id == lot_id)
    lots = query.order_by(
        case((InventoryLot.expiry_date.is_(None), 1), else_=0),
        InventoryLot.expiry_date.asc(), InventoryLot.received_at.asc(), InventoryLot.id.asc(),
    ).with_for_update().all()
    available = sum(int(lot.quantity_on_hand or 0) for lot in lots)
    if available < quantity:
        message = "Insufficient unexpired lot stock" if not allow_expired else "Insufficient lot stock"
        raise HTTPException(status_code=409, detail=message)
    allocations = []
    remaining = quantity
    for lot in lots:
        amount = min(remaining, int(lot.quantity_on_hand))
        if amount:
            lot.quantity_on_hand -= amount
            allocations.append((lot, amount))
            remaining -= amount
        if not remaining:
            break
    return allocations


def _publish_inventory_event(event_type: str, item: Inventory) -> None:
    publish_tenant_event(
        event_type=event_type,
        facility_slug=item.facility_slug,
        branch_id=item.branch_id,
        roles=["ADMIN", "BRANCH_ADMIN", "PHARMACIST", "STORE_KEEPER", "DOCTOR", "NURSE"],
        modules=["inventory"],
        resource_id=item.id,
        payload={"sku": item.sku, "current_stock": item.current_stock},
    )


@router.get("", response_model=List[InventoryResponse])
async def get_inventory_items(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    facility_slug: Optional[str] = Query(None),
    category: Optional[str] = Query(None, pattern="^(medication|supplies|equipment)$"),
    search: Optional[str] = Query(None, max_length=100),
    branch_id: Optional[str] = Query(None, max_length=36),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'PHARMACIST', 'STORE_KEEPER', 'DOCTOR', 'NURSE')),
    db: Session = Depends(get_db)
):
    """Paginated list of inventory items"""
    facility = _require_facility(current_user)
    _require_inventory_scope(current_user)
    query = (
        tenant_query(db, Inventory, current_user, requested_branch_id=branch_id)
        .options(joinedload(Inventory.supplier))
        .filter_by(is_active=True)
    )

    # Category filter
    if category:
        query = query.filter_by(category=category)

    # Search filter
    if search:
        query = query.filter(
            Inventory.name.ilike(f'%{search}%') |
            Inventory.sku.ilike(f'%{search}%')
        )

    # Order
    query = query.order_by(Inventory.name)

    # Pagination
    total = query.count()
    items = query.offset((page - 1) * per_page).limit(per_page).all()
    pages = (total + per_page - 1) // per_page

    return [_inventory_response(item) for item in items]


@router.post("", response_model=InventoryResponse, status_code=status.HTTP_201_CREATED)
async def create_inventory_item(
    data: InventoryCreate,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'PHARMACIST', 'STORE_KEEPER')),
    db: Session = Depends(get_db)
):
    """Create a new inventory item"""
    facility = _require_facility(current_user)
    _require_inventory_scope(current_user)
    facility_id = _facility_id(db, current_user, facility)
    role = (current_user.role or "").upper()
    branch_id = current_user.branch_id if role != "ADMIN" else data.branch_id
    if role != "ADMIN" and data.branch_id and data.branch_id != current_user.branch_id:
        raise HTTPException(status_code=404, detail="Branch not found")
    if branch_id and not db.query(Branch.id).filter_by(
        id=branch_id, facility_slug=facility, is_active=True
    ).first():
        raise HTTPException(status_code=404, detail="Branch not found")

    if not data.name or not data.sku or not data.category or not data.unit:
        raise HTTPException(status_code=400, detail="Missing required fields")

    # Check for duplicate SKU in same facility and active
    existing = db_session.query(Inventory).filter_by(
        facility_slug=facility,
        branch_id=branch_id,
        sku=data.sku,
        is_active=True
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail="An item with this SKU already exists in this facility")

    # Validate supplier if provided
    if data.supplier_id:
        supplier = db_session.query(Supplier).filter_by(
            id=data.supplier_id,
            facility_slug=facility,
            is_active=True,
        ).first()
        if not supplier:
            raise HTTPException(status_code=404, detail="Supplier not found")

    expiry_date = _parse_expiry_date(data.expiry_date)

    # Create inventory item
    inventory = Inventory(
        facility_id=facility_id,
        facility_slug=facility,
        branch_id=branch_id,
        name=data.name,
        sku=data.sku,
        category=data.category,
        unit=data.unit,
        reorder_level=data.reorder_level or 0,
        reorder_quantity=data.reorder_quantity or 0,
        current_stock=data.current_stock or 0,
        expiry_date=expiry_date,
        supplier_id=data.supplier_id,
        unit_cost=Decimal(str(data.unit_cost or 0))
    )
    db_session.add(inventory)
    try:
        db_session.flush()
        opening_stock = int(inventory.current_stock or 0)
        opening_lot = None
        if opening_stock > 0:
            opening_lot = InventoryLot(
                facility_id=facility_id,
                facility_slug=facility,
                branch_id=branch_id,
                inventory_id=inventory.id,
                lot_number="OPENING",
                expiry_date=expiry_date,
                quantity_received=opening_stock,
                quantity_on_hand=opening_stock,
                unit_cost=inventory.unit_cost or 0,
                supplier_id=inventory.supplier_id,
                received_at=utc_now(),
                created_by_user_id=str(current_user.id),
            )
            db_session.add(opening_lot)
            db_session.flush()
        db_session.add(InventoryMovement(
            facility_id=facility_id,
            facility_slug=facility,
            branch_id=branch_id,
            inventory_id=inventory.id,
            lot_id=opening_lot.id if opening_lot else None,
            actor_user_id=str(current_user.id),
            movement_type="INITIAL",
            quantity_delta=opening_stock,
            quantity_before=0,
            quantity_after=opening_stock,
            unit_cost=inventory.unit_cost,
            reason="Opening stock recorded when item was created",
            idempotency_key=f"inventory-initial:{inventory.id}",
        ))
        db_session.commit()
        db_session.refresh(inventory)
    except IntegrityError:
        db_session.rollback()
        raise HTTPException(status_code=409, detail="An item with this SKU already exists in this stock location")
    _publish_inventory_event("inventory.item_created", inventory)

    return _inventory_response(inventory)


@router.get("/low-stock", response_model=List[LowStockItemResponse])
async def get_low_stock(
    facility_slug: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=100),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'PHARMACIST', 'STORE_KEEPER')),
    db: Session = Depends(get_db)
):
    """Get items that are below reorder level"""
    facility = _require_facility(current_user)
    _require_inventory_scope(current_user)
    items = tenant_query(db_session, Inventory, current_user).filter(
        Inventory.is_active.is_(True),
        Inventory.current_stock <= Inventory.reorder_level,
    ).order_by(Inventory.current_stock).offset((page - 1) * per_page).limit(per_page).all()

    return [
        LowStockItemResponse(
            id=str(item.id),
            medication_id=str(item.id),
            medication_name=item.name,
            quantity=item.current_stock or 0,
            reorder_level=item.reorder_level or 0,
            facility_slug=item.facility_slug
        )
        for item in items
    ]


@router.post("/reorder", response_model=MessageResponse)
async def create_reorder_requests(
    data: ReorderRequest,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'PHARMACIST')),
    db: Session = Depends(get_db)
):
    """Create reorder requests for low stock items (placeholder)"""
    facility = _require_facility(current_user)
    _require_inventory_scope(current_user)
    items = tenant_query(db_session, Inventory, current_user).filter(
        Inventory.id.in_(data.item_ids),
        Inventory.is_active.is_(True)
    ).all()

    if not items:
        raise HTTPException(status_code=404, detail="No valid inventory items found")

    return MessageResponse(message=f"Created {len(items)} reorder request(s)")


@router.get("/movements", response_model=List[InventoryMovementResponse])
async def get_inventory_movements(
    inventory_id: Optional[str] = Query(None, max_length=36),
    branch_id: Optional[str] = Query(None, max_length=36),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=100),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'PHARMACIST', 'STORE_KEEPER')),
    db: Session = Depends(get_db),
):
    _require_inventory_scope(current_user)
    query = tenant_query(db, InventoryMovement, current_user, requested_branch_id=branch_id)
    if inventory_id:
        query = query.filter(InventoryMovement.inventory_id == inventory_id)
    rows = query.order_by(InventoryMovement.created_at.desc(), InventoryMovement.id.desc()) \
        .offset((page - 1) * per_page).limit(per_page).all()
    return [InventoryMovementResponse(
        id=str(row.id), inventory_id=str(row.inventory_id), facility_slug=row.facility_slug,
        lot_id=str(row.lot_id) if row.lot_id else None,
        transfer_id=str(row.transfer_id) if row.transfer_id else None,
        branch_id=str(row.branch_id) if row.branch_id else None,
        movement_type=row.movement_type, quantity_delta=row.quantity_delta,
        quantity_before=row.quantity_before, quantity_after=row.quantity_after,
        unit_cost=float(row.unit_cost) if row.unit_cost is not None else None,
        reason=row.reason, reference=row.reference,
        actor_user_id=str(row.actor_user_id) if row.actor_user_id else None,
        created_at=row.created_at.isoformat() if row.created_at else "",
    ) for row in rows]


@router.get("/lots", response_model=List[InventoryLotResponse])
async def get_inventory_lots(
    inventory_id: Optional[str] = Query(None, max_length=36),
    include_empty: bool = Query(False),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=100),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'PHARMACIST', 'STORE_KEEPER')),
    db: Session = Depends(get_db),
):
    _require_inventory_scope(current_user)
    query = tenant_query(db, InventoryLot, current_user)
    if inventory_id:
        query = query.filter(InventoryLot.inventory_id == inventory_id)
    if not include_empty:
        query = query.filter(InventoryLot.quantity_on_hand > 0)
    rows = query.order_by(
        case((InventoryLot.expiry_date.is_(None), 1), else_=0),
        InventoryLot.expiry_date.asc(),
        InventoryLot.received_at.asc(),
        InventoryLot.id.asc(),
    ).offset((page - 1) * per_page).limit(per_page).all()
    return [_lot_response(row) for row in rows]


@router.post("/lots/{lot_id}/reconcile", response_model=InventoryLotResponse)
async def reconcile_inventory_lot(
    lot_id: str,
    data: InventoryLotReconcile,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'STORE_KEEPER', 'PHARMACIST')),
    db: Session = Depends(get_db),
):
    """Record a physical count as an audited, idempotent lot correction."""
    facility_slug = _require_facility(current_user)
    _require_inventory_scope(current_user)
    lot = tenant_query(db, InventoryLot, current_user).filter_by(id=lot_id).first()
    if not lot:
        raise HTTPException(status_code=404, detail="Inventory lot not found")
    item = tenant_query(db, Inventory, current_user).filter_by(id=lot.inventory_id).with_for_update().first()
    if not item or not item.is_active:
        raise HTTPException(status_code=404, detail="Inventory item not found")
    lot = tenant_query(db, InventoryLot, current_user).filter_by(id=lot_id).with_for_update().first()
    if not lot:
        raise HTTPException(status_code=404, detail="Inventory lot not found")
    facility_id = _facility_id(db, current_user, facility_slug)
    item.facility_id = facility_id
    _ensure_inventory_lot_balance(db, item, current_user)
    try:
        claim = WriteIdempotencyService.claim(
            facility_slug=facility_slug,
            facility_id=facility_id,
            actor_id=current_user.id,
            operation="inventory.lot.reconcile",
            idempotency_key=idempotency_key,
            payload={"lot_id": lot_id, **data.model_dump()},
        )
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if claim.replay:
        if claim.record.resource_id != str(lot.id):
            raise HTTPException(status_code=409, detail="Idempotency replay target mismatch")
        return _lot_response(lot)

    previous_lot_quantity = int(lot.quantity_on_hand or 0)
    counted_quantity = int(data.counted_quantity)
    delta = counted_quantity - previous_lot_quantity
    aggregate_before = int(item.current_stock or 0)
    aggregate_after = aggregate_before + delta
    if aggregate_after < 0:
        raise HTTPException(status_code=409, detail="Count correction would make total stock negative")
    lot.quantity_on_hand = counted_quantity
    if delta > 0:
        lot.quantity_received += delta
    item.current_stock = aggregate_after
    db.add(InventoryMovement(
        facility_id=facility_id,
        facility_slug=facility_slug,
        branch_id=item.branch_id,
        inventory_id=item.id,
        lot_id=lot.id,
        actor_user_id=str(current_user.id),
        movement_type="STOCK_COUNT",
        quantity_delta=delta,
        quantity_before=aggregate_before,
        quantity_after=aggregate_after,
        unit_cost=lot.unit_cost,
        reason=Validators.sanitize_string(data.reason),
        idempotency_key=f"inventory-reconcile:{claim.record.id}",
    ))
    AuditLogService.log_action(
        user_id=str(current_user.id),
        action="inventory.lot.reconciled",
        resource_type="inventory_lot",
        resource_id=str(lot.id),
        details={
            "inventory_id": str(item.id),
            "branch_id": item.branch_id,
            "lot_number": lot.lot_number,
            "system_quantity": previous_lot_quantity,
            "counted_quantity": counted_quantity,
            "quantity_delta": delta,
            "reason": Validators.sanitize_string(data.reason),
        },
        facility_id=facility_id,
        facility_slug=facility_slug,
        session=db,
        commit=False,
        raise_on_error=True,
    )
    WriteIdempotencyService.complete(
        claim.record,
        resource_type="inventory_lot",
        resource_id=lot.id,
        response_status=status.HTTP_200_OK,
    )
    db.add_all([lot, item])
    db.commit()
    db.refresh(lot)
    _publish_inventory_event("inventory.stock_reconciled", item)
    return _lot_response(lot)


@router.post("/transfers", response_model=InventoryTransferResponse, status_code=status.HTTP_201_CREATED)
async def transfer_inventory_lot(
    data: InventoryTransferCreate,
    response: Response,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    current_user: User = Depends(role_required('ADMIN')),
    db: Session = Depends(get_db),
):
    facility_slug = _require_facility(current_user)
    facility_id = _facility_id(db, current_user, facility_slug)
    if data.source_inventory_id == data.destination_inventory_id:
        raise HTTPException(status_code=422, detail="Choose different source and destination stock locations")
    try:
        claim = WriteIdempotencyService.claim(
            facility_slug=facility_slug,
            facility_id=facility_id,
            actor_id=current_user.id,
            operation="inventory.transfer.create",
            idempotency_key=idempotency_key,
            payload=data.model_dump(),
        )
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    if claim.replay:
        transfer = db.query(InventoryTransfer).filter_by(
            id=claim.record.resource_id,
            facility_id=facility_id,
            facility_slug=facility_slug,
        ).first()
        if not transfer:
            raise HTTPException(status_code=409, detail="Transfer replay could not be reconciled")
        response.status_code = status.HTTP_200_OK
        return _transfer_response(transfer)

    items = db.query(Inventory).filter(
        Inventory.id.in_([data.source_inventory_id, data.destination_inventory_id]),
        Inventory.facility_slug == facility_slug,
        Inventory.is_active.is_(True),
    ).order_by(Inventory.id.asc()).with_for_update().all()
    if len(items) != 2:
        raise HTTPException(status_code=404, detail="Inventory location not found")
    by_id = {str(item.id): item for item in items}
    source = by_id[data.source_inventory_id]
    destination = by_id[data.destination_inventory_id]
    for item in items:
        if item.facility_id and str(item.facility_id) != facility_id:
            raise HTTPException(status_code=404, detail="Inventory location not found")
        if item.branch_id and not db.query(Branch.id).filter_by(
            id=item.branch_id, facility_id=facility_id, facility_slug=facility_slug, is_active=True,
        ).first():
            raise HTTPException(status_code=404, detail="Inventory location not found")
        item.facility_id = facility_id
        _ensure_inventory_lot_balance(db, item, current_user)
    if source.branch_id == destination.branch_id:
        raise HTTPException(status_code=422, detail="Transfers must move stock between different branches")
    if (source.sku, source.category, source.unit) != (destination.sku, destination.category, destination.unit):
        raise HTTPException(status_code=409, detail="Source and destination items must have the same SKU, category, and unit")

    source_lot = db.query(InventoryLot).filter_by(
        id=data.source_lot_id,
        facility_id=facility_id,
        facility_slug=facility_slug,
        inventory_id=source.id,
        branch_id=source.branch_id,
    ).with_for_update().first()
    if not source_lot:
        raise HTTPException(status_code=404, detail="Source lot not found")
    if source_lot.expiry_date and source_lot.expiry_date < date.today():
        raise HTTPException(status_code=409, detail="Expired lots cannot be transferred")
    quantity = int(data.quantity)
    if int(source_lot.quantity_on_hand or 0) < quantity or int(source.current_stock or 0) < quantity:
        raise HTTPException(status_code=409, detail="Insufficient stock in the selected source lot")

    destination_lot = db.query(InventoryLot).filter_by(
        facility_id=facility_id,
        facility_slug=facility_slug,
        inventory_id=destination.id,
        branch_id=destination.branch_id,
        lot_number=source_lot.lot_number,
    ).with_for_update().first()
    if destination_lot and destination_lot.expiry_date != source_lot.expiry_date:
        raise HTTPException(status_code=409, detail="The destination has a conflicting batch expiry")

    now = utc_now()
    transfer = InventoryTransfer(
        facility_id=facility_id,
        facility_slug=facility_slug,
        source_branch_id=source.branch_id,
        destination_branch_id=destination.branch_id,
        source_inventory_id=source.id,
        destination_inventory_id=destination.id,
        source_lot_id=source_lot.id,
        destination_lot_id=destination_lot.id if destination_lot else str(uuid.uuid4()),
        quantity=quantity,
        reason=data.reason.strip(),
        actor_user_id=str(current_user.id),
        idempotency_key=claim.record.idempotency_key,
    )
    if not destination_lot:
        destination_lot = InventoryLot(
            id=transfer.destination_lot_id,
            facility_id=facility_id,
            facility_slug=facility_slug,
            branch_id=destination.branch_id,
            inventory_id=destination.id,
            lot_number=source_lot.lot_number,
            expiry_date=source_lot.expiry_date,
            quantity_received=quantity,
            quantity_on_hand=quantity,
            unit_cost=source_lot.unit_cost,
            supplier_id=source_lot.supplier_id,
            received_at=now,
            created_by_user_id=str(current_user.id),
        )
        db.add(destination_lot)
    else:
        destination_lot.quantity_received += quantity
        destination_lot.quantity_on_hand += quantity

    source_before = int(source.current_stock or 0)
    destination_before = int(destination.current_stock or 0)
    source.current_stock = source_before - quantity
    destination.current_stock = destination_before + quantity
    source_lot.quantity_on_hand -= quantity
    db.add(transfer)
    db.flush()
    db.add_all([
        InventoryMovement(
            facility_id=facility_id, facility_slug=facility_slug,
            branch_id=source.branch_id, inventory_id=source.id,
            lot_id=source_lot.id, transfer_id=transfer.id,
            actor_user_id=str(current_user.id), movement_type="TRANSFER_OUT",
            quantity_delta=-quantity, quantity_before=source_before,
            quantity_after=source_before - quantity, unit_cost=source_lot.unit_cost,
            reason=data.reason.strip(), reference=str(transfer.id),
            idempotency_key=f"inventory-transfer-out:{transfer.id}",
        ),
        InventoryMovement(
            facility_id=facility_id, facility_slug=facility_slug,
            branch_id=destination.branch_id, inventory_id=destination.id,
            lot_id=destination_lot.id, transfer_id=transfer.id,
            actor_user_id=str(current_user.id), movement_type="TRANSFER_IN",
            quantity_delta=quantity, quantity_before=destination_before,
            quantity_after=destination_before + quantity, unit_cost=destination_lot.unit_cost,
            reason=data.reason.strip(), reference=str(transfer.id),
            idempotency_key=f"inventory-transfer-in:{transfer.id}",
        ),
    ])
    AuditLogService.log_action(
        user_id=str(current_user.id), action="inventory.stock.transferred",
        resource_type="inventory_transfer", resource_id=transfer.id,
        details={"quantity": quantity, "source_branch_id": source.branch_id,
                 "destination_branch_id": destination.branch_id, "reason": data.reason.strip()},
        facility_id=facility_id, facility_slug=facility_slug,
        session=db, commit=False, raise_on_error=True,
    )
    WriteIdempotencyService.complete(
        claim.record, resource_type="inventory_transfer",
        resource_id=transfer.id, response_status=status.HTTP_201_CREATED,
    )
    db.commit()
    db.refresh(transfer)
    response.status_code = status.HTTP_201_CREATED
    _publish_inventory_event("inventory.transfer_out", source)
    _publish_inventory_event("inventory.transfer_in", destination)
    return _transfer_response(transfer)


@router.get("/transfers", response_model=List[InventoryTransferResponse])
async def get_inventory_transfers(
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=100),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'STORE_KEEPER')),
    db: Session = Depends(get_db),
):
    _require_inventory_scope(current_user)
    query = tenant_query(db, InventoryTransfer, current_user)
    if (current_user.role or "").upper() == "BRANCH_ADMIN":
        branch_id = current_user.branch_id
        query = query.filter(or_(
            InventoryTransfer.source_branch_id == branch_id,
            InventoryTransfer.destination_branch_id == branch_id,
        ))
    rows = query.order_by(InventoryTransfer.created_at.desc(), InventoryTransfer.id.desc()) \
        .offset((page - 1) * per_page).limit(per_page).all()
    return [_transfer_response(row) for row in rows]


@router.get("/{item_id}", response_model=InventoryResponse)
async def get_inventory_item(
    item_id: str,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'PHARMACIST', 'STORE_KEEPER', 'DOCTOR', 'NURSE')),
    db: Session = Depends(get_db)
):
    """Get inventory item by ID"""
    facility = _require_facility(current_user)
    _require_inventory_scope(current_user)
    item = tenant_query(db_session, Inventory, current_user).filter_by(id=item_id).first()

    if not item or not item.is_active:
        raise HTTPException(status_code=404, detail="Inventory item not found")

    return _inventory_response(item)


@router.put("/{item_id}", response_model=InventoryResponse)
async def update_inventory_item(
    item_id: str,
    data: InventoryUpdate,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'PHARMACIST', 'STORE_KEEPER')),
    db: Session = Depends(get_db)
):
    """Update inventory item"""
    facility = _require_facility(current_user)
    _require_inventory_scope(current_user)
    item = tenant_query(db_session, Inventory, current_user).filter_by(id=item_id).first()

    if not item or not item.is_active:
        raise HTTPException(status_code=404, detail="Inventory item not found")

    # Update fields with validation
    if data.name is not None:
        item.name = Validators.sanitize_string(data.name)
    if data.sku is not None:
        # Check for duplicate SKU in same facility (excluding self)
        existing = db_session.query(Inventory).filter(
            Inventory.facility_slug == item.facility_slug,
            Inventory.branch_id == item.branch_id,
            Inventory.sku == data.sku,
            Inventory.is_active == True,
            Inventory.id != item_id
        ).first()
        if existing:
            raise HTTPException(status_code=400, detail="An item with this SKU already exists in this facility")
        item.sku = Validators.sanitize_string(data.sku)
    if data.category is not None:
        if data.category not in Inventory.CATEGORIES:
            raise HTTPException(status_code=400, detail=f"Invalid category. Must be one of: {', '.join(Inventory.CATEGORIES)}")
        item.category = data.category
    if data.unit is not None:
        item.unit = data.unit
    if data.reorder_level is not None:
        item.reorder_level = data.reorder_level
    if data.reorder_quantity is not None:
        item.reorder_quantity = data.reorder_quantity
    if data.supplier_id is not None:
        if data.supplier_id:
            supplier = db_session.query(Supplier).filter_by(
                id=data.supplier_id,
                facility_slug=facility,
                is_active=True,
            ).first()
            if not supplier:
                raise HTTPException(status_code=404, detail="Supplier not found")
        item.supplier_id = data.supplier_id
    if data.unit_cost is not None:
        item.unit_cost = Decimal(str(data.unit_cost))
    if data.expiry_date is not None:
        if data.expiry_date:
            try:
                item.expiry_date = _parse_expiry_date(data.expiry_date)
            except HTTPException:
                raise
        else:
            item.expiry_date = None

    item.save()
    db_session.commit()
    _publish_inventory_event("inventory.item_updated", item)

    return _inventory_response(item)


@router.delete("/{item_id}", response_model=MessageResponse)
async def deactivate_inventory_item(
    item_id: str,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN')),
    db: Session = Depends(get_db)
):
    """Deactivate inventory item (soft delete)"""
    facility = _require_facility(current_user)
    _require_inventory_scope(current_user)
    item = tenant_query(db_session, Inventory, current_user).filter_by(id=item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Inventory item not found")

    if item.current_stock > 0:
        raise HTTPException(status_code=400, detail="Cannot delete item with current stock > 0")

    item.is_active = False
    item.save()
    db_session.commit()
    _publish_inventory_event("inventory.item_deleted", item)

    return MessageResponse(message="Inventory item deactivated successfully")


@router.put("/{item_id}/stock", response_model=InventoryResponse)
async def update_stock(
    item_id: str,
    data: StockUpdate,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'PHARMACIST', 'STORE_KEEPER')),
    db: Session = Depends(get_db)
):
    """Update stock level"""
    facility = _require_facility(current_user)
    _require_inventory_scope(current_user)
    try:
        claim = WriteIdempotencyService.claim(
            facility_slug=facility,
            facility_id=current_user.facility_id,
            actor_id=current_user.id,
            operation="inventory.stock.update",
            idempotency_key=idempotency_key,
            payload={"item_id": item_id, **data.model_dump()},
        )
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    item = (
        tenant_query(db_session, Inventory, current_user)
        .filter_by(id=item_id)
        .with_for_update()
        .first()
    )

    if not item or not item.is_active:
        raise HTTPException(status_code=404, detail="Inventory item not found")
    if claim.replay:
        if claim.record.resource_id != str(item.id):
            raise HTTPException(status_code=409, detail="Idempotency replay target mismatch")
        return _inventory_response(item)

    if len(data.reason.strip()) < 3:
        raise HTTPException(status_code=422, detail="A reason of at least 3 characters is required")

    adjustment_type = data.adjustment_type
    facility_id = _facility_id(db, current_user, facility)
    item.facility_id = facility_id
    _ensure_inventory_lot_balance(db, item, current_user)
    before = int(item.current_stock or 0)
    amount = int(data.current_stock)
    if adjustment_type == "set":
        after = amount
        delta = after - before
    elif adjustment_type == "addition":
        after = before + amount
        delta = amount
    else:
        if amount > before:
            raise HTTPException(status_code=400, detail="Insufficient stock for reduction")
        after = before - amount
        delta = -amount

    expiry_date = _parse_expiry_date(data.expiry_date)
    if delta > 0:
        if item.category == "medication" and (not data.lot_number or not expiry_date):
            raise HTTPException(status_code=422, detail="Medication receipts require a lot number and expiry date")
        if expiry_date and expiry_date < date.today():
            raise HTTPException(status_code=422, detail="Expired stock cannot be received")
        lot_number = Validators.sanitize_string(data.lot_number or "").strip()
        if len(lot_number) > 100:
            raise HTTPException(status_code=422, detail="Lot number must be at most 100 characters")
        if not lot_number:
            lot_number = "UNTRACKED" if adjustment_type == "addition" else f"COUNT-{claim.record.id[:12]}"
        lot = _receive_inventory_lot(db, item, current_user, lot_number, expiry_date, delta)
        movement_allocations = [(lot, delta)]
    elif delta < 0:
        movement_allocations = _issue_inventory_lots(
            db, item, -delta,
            allow_expired=adjustment_type in {"set", "disposal"},
            lot_id=data.lot_id,
        )
    else:
        movement_allocations = []

    item.current_stock = after
    delta = after - before
    movement_type = {
        "set": "COUNT_ADJUSTMENT", "addition": "RECEIPT",
        "reduction": "ISSUE", "disposal": "DISPOSAL",
    }[adjustment_type]
    balance = before
    for index, (lot, quantity) in enumerate(movement_allocations):
        next_balance = balance + quantity if delta > 0 else balance - quantity
        db.add(InventoryMovement(
            facility_id=facility_id,
            facility_slug=facility,
            branch_id=item.branch_id,
            inventory_id=item.id,
            lot_id=lot.id,
            actor_user_id=str(current_user.id),
            movement_type=movement_type,
            quantity_delta=quantity if delta > 0 else -quantity,
            quantity_before=balance,
            quantity_after=next_balance,
            unit_cost=lot.unit_cost,
            reason=data.reason.strip(),
            reference=data.reference.strip() if data.reference else None,
            idempotency_key=f"inventory-stock:{claim.record.id}:{index}",
        ))
        balance = next_balance
    AuditLogService.log_action(
        user_id=str(current_user.id), action="inventory.stock.adjusted",
        resource_type="inventory", resource_id=str(item.id),
        details={"branch_id": item.branch_id, "movement_type": movement_type,
                 "quantity_delta": delta, "reason": data.reason.strip()},
        facility_id=item.facility_id, facility_slug=facility,
        session=db_session, commit=False, raise_on_error=True,
    )

    db_session.add(item)
    WriteIdempotencyService.complete(
        claim.record,
        resource_type="inventory",
        resource_id=item.id,
        response_status=status.HTTP_200_OK,
    )
    db_session.commit()
    db_session.refresh(item)
    _publish_inventory_event("inventory.stock_updated", item)

    return _inventory_response(item)
