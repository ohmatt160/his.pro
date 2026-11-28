"""
Laboratory Routes - FastAPI Version
Converted from Flask-RESTx lab_resource.py
"""

from fastapi import APIRouter, Depends, Header, HTTPException, status, Query, Response
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field
from typing import Optional, List
import logging
from datetime import UTC, datetime

from app.extensions import get_db
from app.schemas.laboratory import LabTestResponse, LabTestCreate, LabOrderResponse, LabOrderCreate, LabOrderUpdate, \
    LabResultResponse, LabResultCreate, LabResultAmendment
from app.services.clinical_workflow_service import ClinicalWorkflowService
from app.services.lab_service import LabService
from app.services.order_workflow_service import OrderWorkflowService
from app.services.patient_notification_service import PatientNotificationService
from app.services.realtime_service import publish_tenant_event
from app.utils.dependencies import get_current_user, role_required
from app.utils.branch_scope import ensure_patient_branch_access, require_facility_slug, require_tenant_row, tenant_query
from app.models.user import User
from app.models.patient import Patient
from app.models.facility import Facility
from app.models.lab import LabOrder, LabResult, LabResultRevision
from app.models.billing import Invoice
from app.utils.idempotency import (
    IdempotencyConflictError,
    idempotency_payload_hash,
    require_idempotency_key,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/laboratory", tags=["laboratory"])


def _lab_test_response(test) -> LabTestResponse:
    return LabTestResponse(
        id=str(test.id),
        name=test.name,
        code=test.code,
        description=test.description,
        category=test.category,
        unit=test.unit,
        reference_range=test.reference_range,
        price=float(test.price) if test.price is not None else None,
        is_active=test.is_active,
        is_public=test.is_public,
        preparation_instructions=test.preparation_instructions,
        turnaround_hours=test.turnaround_hours,
        currency=test.currency,
        created_at=test.created_at.isoformat() if test.created_at else "",
        updated_at=test.updated_at.isoformat() if test.updated_at else None
    )


def _lab_order_response(order, result=None) -> LabOrderResponse:
    return LabOrderResponse(
        id=str(order.id),
        patient_id=str(order.patient_id),
        test_id=str(order.test_id),
        ordered_by=str(order.ordered_by),
        status=order.status,
        priority=order.priority,
        notes=order.notes,
        completed_at=order.completed_date.isoformat() if order.completed_date else None,
        facility_slug=order.facility_slug,
        department_id=order.department_id,
        branch_id=order.branch_id or order.department_id,
        price_snapshot=float(order.price_snapshot) if order.price_snapshot is not None else None,
        currency_snapshot=order.currency_snapshot,
        invoice_id=order.invoice_id,
        result=_lab_result_response(result) if result else None,
        created_at=order.created_at.isoformat() if order.created_at else "",
        updated_at=order.updated_at.isoformat() if order.updated_at else None
    )


def _lab_result_response(result) -> LabResultResponse:
    return LabResultResponse(
        id=str(result.id),
        order_id=str(result.order_id),
        entered_by=str(result.entered_by_user_id) if result.entered_by_user_id else None,
        value=result.value,
        is_abnormal=result.is_abnormal,
        notes=result.notes,
        status=result.status,
        revision_number=result.revision_number,
        reviewed_by=str(result.reviewed_by_user_id) if result.reviewed_by_user_id else None,
        released_at=result.released_at.isoformat() if result.released_at else None,
        created_at=result.created_at.isoformat() if result.created_at else "",
        updated_at=result.updated_at.isoformat() if result.updated_at else None
    )


def _ensure_lab_order_branch_access(order: LabOrder, current_user: User, db: Session) -> None:
    patient = db.query(Patient).filter_by(
        id=order.patient_id,
        facility_slug=order.facility_slug,
    ).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Lab order not found")
    ensure_patient_branch_access(
        patient,
        current_user,
        order.branch_id or order.department_id,
    )


# ==================== Lab Tests ====================

@router.get("/tests", response_model=List[LabTestResponse])
async def get_lab_tests(
    active_only: bool = Query(True),
    page: int = Query(1, ge=1),
    per_page: int = Query(100, ge=1, le=200),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'LAB_TECH', 'DOCTOR')),
    db: Session = Depends(get_db)
):
    facility_slug = require_facility_slug(current_user)
    tests = LabService.get_all_lab_tests(
        facility_slug,
        active_only=active_only,
        page=page,
        per_page=per_page,
    )
    return [_lab_test_response(t) for t in tests]


@router.post("/tests", response_model=LabTestResponse, status_code=status.HTTP_201_CREATED)
async def create_lab_test(
    data: LabTestCreate,
    current_user: User = Depends(role_required('ADMIN')),
    db: Session = Depends(get_db)
):
    facility_slug = require_facility_slug(current_user)
    test, error = LabService.create_lab_test(
        data.model_dump(),
        facility_slug,
        current_user.facility_id,
    )
    if error:
        raise HTTPException(status_code=400, detail=error)

    return _lab_test_response(test)


@router.get("/tests/{test_id}", response_model=LabTestResponse)
async def get_lab_test(
    test_id: str,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'LAB_TECH', 'DOCTOR')),
    db: Session = Depends(get_db)
):
    test = LabService.get_lab_test_by_id(test_id, require_facility_slug(current_user))
    if not test:
        raise HTTPException(status_code=404, detail="Lab test not found")

    return _lab_test_response(test)


@router.put("/tests/{test_id}", response_model=LabTestResponse)
async def update_lab_test(
    test_id: str,
    data: LabTestCreate,
    current_user: User = Depends(role_required('ADMIN')),
    db: Session = Depends(get_db)
):
    test = LabService.get_lab_test_by_id(test_id, require_facility_slug(current_user))
    if not test:
        raise HTTPException(status_code=404, detail="Lab test not found")

    updated_test = LabService.update_lab_test(test, data.model_dump(exclude_unset=True))

    return _lab_test_response(updated_test)


# ==================== Lab Orders ====================

@router.get("/orders", response_model=List[LabOrderResponse])
async def get_lab_orders(
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=100),
    patient_id: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    branch_id: Optional[str] = Query(None, max_length=36),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'DOCTOR', 'NURSE', 'LAB_TECH')),
    db: Session = Depends(get_db)
):
    facility_slug = require_facility_slug(current_user)
    query = tenant_query(db, LabOrder, current_user, branch_id)

    if patient_id:
        # Verify patient belongs to facility
        patient = db.query(Patient).filter_by(id=patient_id, facility_slug=facility_slug).first()
        if not patient:
            return []
        ensure_patient_branch_access(patient, current_user, branch_id)
        query = query.filter_by(patient_id=patient_id)
    if status:
        if status == "AWAITING_PAYMENT" and current_user.role == "LAB_TECH":
            return []
        query = query.filter_by(status=status)
    else:
        visible_statuses = ["PENDING", "COLLECTED", "IN_PROGRESS", "RESULT_REVIEW", "COMPLETED"]
        if current_user.role != "LAB_TECH":
            visible_statuses.append("AWAITING_PAYMENT")
        query = query.filter(LabOrder.status.in_(visible_statuses))
    orders = (
        query.order_by(LabOrder.order_date.desc())
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )
    order_ids = [order.id for order in orders]
    results_by_order_id = {
        result.order_id: result
        for result in (
            db.query(LabResult)
            .join(LabOrder, LabOrder.id == LabResult.order_id)
            .filter(
                LabResult.order_id.in_(order_ids),
                LabOrder.facility_slug == facility_slug,
            )
            .all()
            if order_ids
            else []
        )
    }

    return [_lab_order_response(o, results_by_order_id.get(o.id)) for o in orders]


@router.post("/orders", response_model=LabOrderResponse, status_code=status.HTTP_201_CREATED)
async def create_lab_order(
    data: LabOrderCreate,
    response: Response,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'DOCTOR', 'NURSE')),
    db: Session = Depends(get_db)
):
    facility_slug = require_facility_slug(current_user)
    idempotency_key = require_idempotency_key(idempotency_key)

    patient = db.query(Patient).filter_by(id=data.patient_id, facility_slug=facility_slug).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    branch_id = ensure_patient_branch_access(patient, current_user, data.branch_id or data.department_id)

    test = LabService.get_lab_test_by_id(data.test_id, facility_slug)
    if not test:
        raise HTTPException(status_code=404, detail="Lab test not found")

    payload = data.model_dump()
    payload['facility_id'] = current_user.facility_id
    payload['facility_slug'] = facility_slug
    payload['branch_id'] = branch_id or patient.branch_id or patient.department_id
    payload['department_id'] = branch_id or patient.department_id
    request_payload = payload.copy()
    payload['price_snapshot'] = test.price or 0
    payload['currency_snapshot'] = test.currency or "NGN"
    payload['test_name'] = test.name

    try:
        order, created = LabService.create_lab_order(
            payload,
            current_user.id,
            idempotency_key=idempotency_key,
            payload_hash=idempotency_payload_hash({
                "facility_slug": facility_slug,
                "order": request_payload,
            }),
        )
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if created:
        OrderWorkflowService.record(
            facility_slug=facility_slug,
            patient_id=order.patient_id,
            order_type="lab",
            order_id=order.id,
            event_type="consultation_order_created",
            status=order.status,
            title="Lab order created",
            message=f"Lab order created for test {test.name}.",
            actor_id=current_user.id,
            target_role="BILLING" if order.status == "AWAITING_PAYMENT" else "LAB_TECH",
            metadata={"test_id": test.id, "test_name": test.name},
        )
        publish_tenant_event(
            event_type="lab_order.created",
            facility_slug=facility_slug,
            branch_id=order.branch_id or order.department_id,
            roles=["ADMIN", "BRANCH_ADMIN", "DOCTOR", "NURSE"],
            modules=["consultations", "records"],
            resource_id=order.id,
            payload={"patient_id": order.patient_id, "status": order.status},
        )
        invoice = db.query(Invoice).filter_by(id=order.invoice_id, facility_slug=facility_slug).first()
        if invoice:
            PatientNotificationService.create(
                facility_slug=facility_slug,
                patient=patient,
                notification_type="bill_created",
                title="Diagnostic bill created",
                message="A new hospital bill is available. Please sign in or contact your care team for details.",
                source_type="invoice",
                source_id=invoice.id,
                metadata={"invoice_number": invoice.invoice_number},
            )
            publish_tenant_event(
                event_type="billing.invoice_created",
                facility_slug=facility_slug,
                branch_id=invoice.branch_id or invoice.department_id,
                roles=["ADMIN", "BRANCH_ADMIN", "RECEPTIONIST", "BILLING"],
                modules=["billing"],
                resource_id=invoice.id,
                payload={"patient_id": invoice.patient_id, "invoice_id": invoice.id, "status": invoice.status},
            )
    else:
        response.status_code = status.HTTP_200_OK

    return _lab_order_response(order)


@router.get("/orders/{order_id}", response_model=LabOrderResponse)
async def get_lab_order(
    order_id: str,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'DOCTOR', 'NURSE', 'LAB_TECH')),
    db: Session = Depends(get_db)
):
    order = LabService.get_lab_order_by_id(order_id)
    require_tenant_row(order, current_user, "Lab order not found")
    _ensure_lab_order_branch_access(order, current_user, db)
    if current_user.role == "LAB_TECH" and order.status == "AWAITING_PAYMENT":
        raise HTTPException(status_code=404, detail="Lab order not found")

    return _lab_order_response(order)


@router.put("/orders/{order_id}", response_model=LabOrderResponse)
async def update_lab_order_status(
    order_id: str,
    data: LabOrderUpdate,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'LAB_TECH')),
    db: Session = Depends(get_db)
):
    facility_slug = require_facility_slug(current_user)
    order = LabService.get_lab_order_by_id(order_id)
    require_tenant_row(order, current_user, "Lab order not found")
    _ensure_lab_order_branch_access(order, current_user, db)
    if current_user.role == "LAB_TECH" and order.status == "AWAITING_PAYMENT":
        raise HTTPException(status_code=404, detail="Lab order not found")

    if not data.status:
        raise HTTPException(status_code=400, detail="Status is required")
    if data.status == "COMPLETED" and order.status != "COMPLETED":
        raise HTTPException(status_code=409, detail="Complete an order by releasing its result")

    previous_status = order.status
    if data.status in {"PENDING", "COLLECTED", "IN_PROGRESS", "COMPLETED"} and order.invoice_id:
        from app.models.billing import Invoice
        invoice = db.query(Invoice).filter_by(
            id=order.invoice_id, facility_slug=facility_slug
        ).first()
        if not invoice or (float(invoice.total or 0) > 0 and invoice.status != "PAID"):
            raise HTTPException(status_code=409, detail="Diagnostic order cannot enter the lab worklist until its invoice is paid in full")
    if data.status == "CANCELLED" and order.invoice_id:
        from sqlalchemy import func
        from app.models.billing import Invoice, Payment
        invoice_query = db.query(Invoice).filter_by(id=order.invoice_id, facility_slug=facility_slug)
        if db.bind and db.bind.dialect.name == "postgresql":
            invoice_query = invoice_query.with_for_update()
        invoice = invoice_query.first()
        if not invoice:
            raise HTTPException(status_code=409, detail="The linked diagnostic invoice is unavailable")
        paid = db.query(func.coalesce(func.sum(Payment.amount), 0)).filter_by(invoice_id=invoice.id).scalar()
        if paid:
            raise HTTPException(status_code=409, detail="A paid diagnostic order requires a refund workflow before cancellation")
        invoice.status = "CANCELLED"
        db.add(invoice)
    updated_order = LabService.update_lab_order_status(order, data.status)
    if updated_order.status == "COLLECTED" and previous_status != "COLLECTED":
        OrderWorkflowService.record(
            facility_slug=facility_slug,
            patient_id=updated_order.patient_id,
            order_type="lab",
            order_id=updated_order.id,
            event_type="lab_sample_collected",
            status=updated_order.status,
            title="Lab sample collected",
            message="Lab sample has been collected.",
            actor_id=current_user.id,
            target_role="LAB_TECH",
            metadata={"test_id": updated_order.test_id},
        )
    publish_tenant_event(
        event_type="lab_order.updated",
        facility_slug=facility_slug,
        branch_id=updated_order.branch_id or updated_order.department_id,
        roles=["ADMIN", "BRANCH_ADMIN", "DOCTOR", "NURSE", "LAB_TECH"],
        modules=["lab", "consultations", "records"],
        resource_id=updated_order.id,
        payload={"patient_id": updated_order.patient_id, "status": updated_order.status},
    )

    return _lab_order_response(updated_order)


# ==================== Lab Results ====================

def _ensure_lab_invoice_paid(order: LabOrder, db: Session, facility_slug: str) -> None:
    if not order.invoice_id:
        return
    invoice = db.query(Invoice).filter_by(
        id=order.invoice_id,
        facility_slug=facility_slug,
    ).first()
    if not invoice or (float(invoice.total or 0) > 0 and invoice.status != "PAID"):
        raise HTTPException(status_code=409, detail="Lab results cannot be released before the diagnostic invoice is paid in full")


def _result_facility_id(order: LabOrder, db: Session) -> str:
    facility_id = order.facility_id or db.query(Facility.id).filter_by(slug=order.facility_slug).scalar()
    if not facility_id:
        raise HTTPException(status_code=409, detail="Facility context is unavailable for this result")
    return str(facility_id)


def _notify_lab_result_released(order: LabOrder, result: LabResult, patient: Patient | None, current_user: User) -> None:
    facility_slug = order.facility_slug
    amended = result.status == "AMENDED"
    OrderWorkflowService.record(
        facility_slug=facility_slug,
        patient_id=order.patient_id,
        order_type="lab",
        order_id=order.id,
        event_type="lab_result_amended" if amended else "lab_result_released",
        status="COMPLETED",
        title="Lab result amended" if amended else "Lab result released",
        message=f"{'Amended result' if amended else 'Result released'} for {order.test.name if order.test else 'lab order'}.",
        actor_id=current_user.id,
        target_role="DOCTOR",
        metadata={"result_id": result.id, "revision_number": result.revision_number, "is_abnormal": result.is_abnormal},
    )
    if patient:
        PatientNotificationService.create(
            facility_slug=facility_slug,
            patient=patient,
            notification_type="lab_result_amended" if amended else "lab_result_ready",
            title="Lab result amended" if amended else "Lab result ready",
            message="Your lab result was amended. Please contact your care team for review." if amended else "Your lab result is ready. Please contact your care team for review.",
            source_type="lab_order",
            source_id=order.id,
            metadata={"result_id": result.id, "revision_number": result.revision_number},
        )
    publish_tenant_event(
        event_type="lab_result.released",
        facility_slug=facility_slug,
        branch_id=order.branch_id or order.department_id,
        roles=["ADMIN", "BRANCH_ADMIN", "DOCTOR", "LAB_TECH"],
        modules=["lab", "consultations", "records"],
        resource_id=order.id,
        payload={"patient_id": order.patient_id, "result_id": result.id, "revision_number": result.revision_number},
    )
    ClinicalWorkflowService.notify_user(
        order.ordered_by,
        facility_slug,
        "info",
        "Lab result ready",
        f"A lab result is ready for order {order.id}",
    )
    OrderWorkflowService.record(
        facility_slug=facility_slug,
        patient_id=order.patient_id,
        order_type="lab",
        order_id=order.id,
        event_type="doctor_notified",
        status="NOTIFIED",
        title="Doctor notified",
        message="Ordering clinician was notified that the lab result is ready.",
        actor_id=current_user.id,
        target_role="DOCTOR",
        metadata={"ordered_by": order.ordered_by},
    )

@router.get("/results/{order_id}", response_model=LabResultResponse)
async def get_lab_result(
    order_id: str,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'DOCTOR', 'LAB_TECH')),
    db: Session = Depends(get_db)
):
    order = LabService.get_lab_order_by_id(order_id)
    require_tenant_row(order, current_user, "Lab order not found")
    _ensure_lab_order_branch_access(order, current_user, db)

    result = LabService.get_result_by_order(order_id)
    if not result:
        raise HTTPException(status_code=404, detail="Lab result not found")

    return _lab_result_response(result)


@router.post("/results/{order_id}", response_model=LabResultResponse, status_code=status.HTTP_201_CREATED)
async def create_lab_result(
    order_id: str,
    data: LabResultCreate,
    response: Response,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'LAB_TECH')),
    db: Session = Depends(get_db)
):
    facility_slug = require_facility_slug(current_user)
    order = LabService.get_lab_order_by_id(order_id)
    require_tenant_row(order, current_user, "Lab order not found")
    _ensure_lab_order_branch_access(order, current_user, db)

    if order.status == "AWAITING_PAYMENT":
        raise HTTPException(status_code=404, detail="Lab order not found")
    _ensure_lab_invoice_paid(order, db, facility_slug)
    if order.status not in {"COLLECTED", "IN_PROGRESS", "RESULT_REVIEW"}:
        raise HTTPException(status_code=409, detail="Collect the specimen before entering a result")
    if not (data.value or "").strip() and not (data.notes or "").strip():
        raise HTTPException(status_code=422, detail="Enter a result value or interpretation note")

    result, created = LabService.create_lab_result(order_id, data.model_dump(), current_user.id)
    if not created:
        if result.status != "DRAFT" or any(
            getattr(result, field) != value
            for field, value in data.model_dump().items()
        ):
            raise HTTPException(status_code=409, detail="A result already exists for this order")
        response.status_code = status.HTTP_200_OK
        return _lab_result_response(result)
    return _lab_result_response(result)


@router.post("/results/{order_id}/release", response_model=LabResultResponse)
async def release_lab_result(
    order_id: str,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'DOCTOR')),
    db: Session = Depends(get_db),
):
    facility_slug = require_facility_slug(current_user)
    order = LabService.get_lab_order_by_id(order_id)
    require_tenant_row(order, current_user, "Lab order not found")
    _ensure_lab_order_branch_access(order, current_user, db)
    result = db.query(LabResult).filter_by(order_id=order.id).with_for_update().first()
    if not result:
        raise HTTPException(status_code=404, detail="Lab result not found")
    if result.status != "DRAFT":
        raise HTTPException(status_code=409, detail="Only a draft result can be released")
    if result.entered_by_user_id and str(result.entered_by_user_id) == str(current_user.id):
        raise HTTPException(status_code=403, detail="A different authorized clinician must review and release this result")
    _ensure_lab_invoice_paid(order, db, facility_slug)

    released_at = datetime.now(UTC).replace(tzinfo=None)
    result.status = "RELEASED"
    result.reviewed_by_user_id = current_user.id
    result.reviewed_at = released_at
    result.released_at = released_at
    result.revision_number = max(int(result.revision_number or 0), 0) + 1
    order.status = "COMPLETED"
    order.completed_date = released_at
    db.add(LabResultRevision(
        result_id=result.id,
        order_id=order.id,
        facility_id=_result_facility_id(order, db),
        facility_slug=facility_slug,
        revision_number=result.revision_number,
        value=result.value,
        is_abnormal=bool(result.is_abnormal),
        notes=result.notes,
        entered_by_user_id=result.entered_by_user_id,
        released_by_user_id=current_user.id,
        released_at=released_at,
    ))
    from app.services.audit_log_service import AuditLogService
    AuditLogService.log_action(
        user_id=current_user.id,
        action="LAB_RESULT_RELEASED",
        resource_type="lab_result",
        resource_id=result.id,
        details={"order_id": order.id, "revision_number": result.revision_number},
        facility_id=_result_facility_id(order, db),
        facility_slug=facility_slug,
        commit=False,
        raise_on_error=True,
        session=db,
    )
    db.commit()
    patient = db.query(Patient).filter_by(id=order.patient_id, facility_slug=facility_slug).first()
    _notify_lab_result_released(order, result, patient, current_user)
    return _lab_result_response(result)


@router.post("/results/{order_id}/amend", response_model=LabResultResponse)
async def amend_lab_result(
    order_id: str,
    data: LabResultAmendment,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'DOCTOR')),
    db: Session = Depends(get_db),
):
    facility_slug = require_facility_slug(current_user)
    order = LabService.get_lab_order_by_id(order_id)
    require_tenant_row(order, current_user, "Lab order not found")
    _ensure_lab_order_branch_access(order, current_user, db)
    result = db.query(LabResult).filter_by(order_id=order.id).with_for_update().first()
    if not result or result.status not in {"RELEASED", "AMENDED"}:
        raise HTTPException(status_code=404, detail="Released lab result not found")
    if result.reviewed_by_user_id and str(result.reviewed_by_user_id) == str(current_user.id):
        raise HTTPException(status_code=403, detail="A different authorized clinician must approve this amendment")
    _ensure_lab_invoice_paid(order, db, facility_slug)

    amendment = data.model_dump()
    if not (amendment["value"] or "").strip() and not (amendment["notes"] or "").strip():
        raise HTTPException(status_code=422, detail="An amended result must contain a value or interpretation note")
    now = datetime.now(UTC).replace(tzinfo=None)
    db.add(LabResultRevision(
        result_id=result.id,
        order_id=order.id,
        facility_id=_result_facility_id(order, db),
        facility_slug=facility_slug,
        revision_number=int(result.revision_number or 1),
        value=result.value,
        is_abnormal=bool(result.is_abnormal),
        notes=result.notes,
        amendment_reason=result.amendment_reason,
        entered_by_user_id=result.entered_by_user_id,
        released_by_user_id=result.reviewed_by_user_id,
        released_at=result.released_at or result.result_date or now,
    ))
    result.value = amendment["value"]
    result.is_abnormal = amendment["is_abnormal"]
    result.notes = amendment["notes"]
    result.amendment_reason = amendment["reason"]
    result.status = "AMENDED"
    result.revision_number = int(result.revision_number or 1) + 1
    result.reviewed_by_user_id = current_user.id
    result.reviewed_at = now
    result.released_at = now
    from app.services.audit_log_service import AuditLogService
    AuditLogService.log_action(
        user_id=current_user.id,
        action="LAB_RESULT_AMENDED",
        resource_type="lab_result",
        resource_id=result.id,
        details={"order_id": order.id, "revision_number": result.revision_number, "reason": amendment["reason"]},
        facility_id=_result_facility_id(order, db),
        facility_slug=facility_slug,
        commit=False,
        raise_on_error=True,
        session=db,
    )
    db.commit()
    patient = db.query(Patient).filter_by(id=order.patient_id, facility_slug=facility_slug).first()
    _notify_lab_result_released(order, result, patient, current_user)
    return _lab_result_response(result)


@router.get("/results/{order_id}/revisions")
async def get_lab_result_revisions(
    order_id: str,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'DOCTOR', 'LAB_TECH')),
    db: Session = Depends(get_db),
):
    order = LabService.get_lab_order_by_id(order_id)
    require_tenant_row(order, current_user, "Lab order not found")
    _ensure_lab_order_branch_access(order, current_user, db)
    revisions = db.query(LabResultRevision).filter_by(
        order_id=order.id,
        facility_slug=require_facility_slug(current_user),
    ).order_by(LabResultRevision.revision_number.desc()).all()
    return [{
        "revision_number": item.revision_number,
        "value": item.value,
        "is_abnormal": item.is_abnormal,
        "notes": item.notes,
        "amendment_reason": item.amendment_reason,
        "entered_by": item.entered_by_user_id,
        "released_by": item.released_by_user_id,
        "released_at": item.released_at.isoformat(),
    } for item in revisions]
