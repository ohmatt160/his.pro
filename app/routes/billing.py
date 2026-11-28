"""
Billing Routes - FastAPI Version
Converted from Flask-RESTx billing_resource.py
"""

from fastapi import APIRouter, Depends, Header, HTTPException, status, Query, Response, UploadFile, File, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from typing import Optional, List
import logging
import hashlib
import json
import re
from datetime import UTC, datetime

from app.extensions import get_db, db_session
from app.schemas.billing import InvoiceResponse, PaymentCreate, PaymentResponse, InvoiceCreate, InvoiceUpdate
from app.services.billing_service import (
    BillingIdempotencyConflictError,
    BillingService,
    BillingValidationError,
)
from app.services.patient_notification_service import PatientNotificationService
from app.services.receipt_service import ReceiptService
from app.services.realtime_service import publish_tenant_event
from app.utils.dependencies import get_current_user, role_required
from app.utils.branch_scope import (
    effective_branch_id,
    ensure_patient_branch_access,
    require_facility_slug,
    require_tenant_row,
    tenant_query,
)
from app.models.user import User
from app.models.patient import Patient
from app.models.billing import Invoice, Payment
from app.models.billing import PaymentAttempt
from app.models.facility import Facility

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/billing", tags=["billing"])
BILLING_IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{16,200}$")


def _require_idempotency_key(value: str | None) -> str:
    if not value or not BILLING_IDEMPOTENCY_KEY_PATTERN.fullmatch(value):
        raise HTTPException(
            status_code=400,
            detail="A valid Idempotency-Key header is required",
        )
    return value


def _payload_hash(payload: dict) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _invoice_response(invoice, payments=None) -> InvoiceResponse:
    invoice_payments = payments if payments is not None else invoice.payments
    paid_amount = sum(float(payment.amount or 0) for payment in invoice_payments)
    amount = float(invoice.total or 0)
    balance = max(amount - paid_amount, 0)

    return InvoiceResponse(
        id=str(invoice.id),
        patient_id=str(invoice.patient_id),
        invoice_number=invoice.invoice_number,
        amount=amount,
        paid_amount=paid_amount,
        balance=balance,
        status=invoice.status,
        due_date=invoice.due_date.isoformat() if invoice.due_date else "",
        paid_date=invoice.paid_date.isoformat() if invoice.paid_date else None,
        notes=invoice.notes,
        facility_slug=invoice.facility_slug,
        branch_id=invoice.branch_id or invoice.department_id,
        department_id=invoice.department_id,
        payments=[_payment_response(payment) for payment in invoice_payments],
        created_at=invoice.created_at.isoformat() if invoice.created_at else "",
        updated_at=invoice.updated_at.isoformat() if invoice.updated_at else None
    )


def _payment_response(payment) -> PaymentResponse:
    has_receipt = bool(payment.receipt_filename)
    return PaymentResponse(
        id=str(payment.id),
        invoice_id=str(payment.invoice_id),
        amount=float(payment.amount or 0),
        payment_method=payment.payment_method,
        reference=payment.reference_number,
        notes=payment.notes,
        processed_by=None,
        has_receipt=has_receipt,
        receipt_original_name=payment.receipt_original_name,
        receipt_content_type=payment.receipt_content_type,
        receipt_size=payment.receipt_size,
        receipt_uploaded_at=payment.receipt_uploaded_at.isoformat() if payment.receipt_uploaded_at else None,
        receipt_url=f"/billing/payments/{payment.id}/receipt" if has_receipt else None,
        created_at=payment.payment_date.isoformat() if payment.payment_date else ""
    )


def _get_payment_for_user(payment_id: str, current_user: User) -> Payment:
    payment = db_session.query(Payment).filter_by(id=payment_id).first()
    if not payment or not payment.invoice:
        raise HTTPException(status_code=404, detail="Payment not found")
    require_tenant_row(payment.invoice, current_user, "Payment not found")
    _ensure_invoice_branch_access(payment.invoice, current_user, db_session)
    return payment


def _publish_billing_event(event_type: str, invoice: Invoice, resource_id: str | None = None) -> None:
    publish_tenant_event(
        event_type=event_type,
        facility_slug=invoice.facility_slug,
        branch_id=invoice.branch_id or invoice.department_id,
        roles=["ADMIN", "BRANCH_ADMIN", "DOCTOR", "RECEPTIONIST", "NURSE", "BILLING"],
        modules=["billing"],
        resource_id=resource_id or invoice.id,
        payload={"patient_id": invoice.patient_id, "invoice_id": invoice.id, "status": invoice.status},
    )


def _ensure_invoice_branch_access(invoice: Invoice, current_user: User, db: Session) -> None:
    patient = db.query(Patient).filter_by(
        id=invoice.patient_id,
        facility_slug=invoice.facility_slug,
    ).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Invoice not found")
    ensure_patient_branch_access(patient, current_user, invoice.branch_id or invoice.department_id)


@router.post("/invoices/{invoice_id}/flutterwave-checkout")
async def create_flutterwave_checkout(
    invoice_id: str,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'RECEPTIONIST', 'BILLING')),
    db: Session = Depends(get_db),
):
    from app.services.flutterwave_service import FlutterwaveError, FlutterwaveService

    facility_slug = require_facility_slug(current_user)
    invoice = db.query(Invoice).filter_by(id=invoice_id, facility_slug=facility_slug).first()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    require_tenant_row(invoice, current_user, "Invoice not found")
    _ensure_invoice_branch_access(invoice, current_user, db)
    patient = db.query(Patient).filter_by(id=invoice.patient_id, facility_slug=facility_slug).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Invoice not found")
    key = _require_idempotency_key(idempotency_key)
    try:
        attempt, created = await FlutterwaveService.create_checkout(
            invoice=invoice,
            patient=patient,
            user=current_user,
            facility_slug=facility_slug,
            key=key,
            payload_hash=_payload_hash({"facility_id": current_user.facility_id, "invoice_id": invoice.id}),
        )
    except FlutterwaveError as exc:
        message = str(exc)
        status_code = 503 if any(term in message for term in ("not enabled", "temporarily", "uncertain")) else 400
        if "Idempotency key" in message or ("payment attempt" in message and "invoice" in message):
            status_code = 409
        raise HTTPException(status_code=status_code, detail=message)
    return {"attempt_id": attempt.id, "status": attempt.status, "checkout_url": attempt.checkout_url}


@router.get("/payment-attempts/{attempt_id}")
async def get_payment_attempt(
    attempt_id: str,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'RECEPTIONIST', 'BILLING')),
    db: Session = Depends(get_db),
):
    facility_slug = require_facility_slug(current_user)
    attempt = tenant_query(db, PaymentAttempt, current_user).filter_by(
        id=attempt_id,
        facility_slug=facility_slug,
    ).first()
    if not attempt:
        raise HTTPException(status_code=404, detail="Payment attempt not found")
    invoice = db.query(Invoice).filter_by(id=attempt.invoice_id, facility_slug=facility_slug).first()
    if not invoice:
        raise HTTPException(status_code=404, detail="Payment attempt not found")
    _ensure_invoice_branch_access(invoice, current_user, db)
    return {"attempt_id": attempt.id, "status": attempt.status, "currency": attempt.currency}


@router.post("/flutterwave/webhook")
async def flutterwave_webhook(request: Request, verif_hash: str | None = Header(None, alias="verif-hash")):
    from app.services.flutterwave_service import FlutterwaveError, FlutterwaveService

    if not FlutterwaveService.enabled():
        raise HTTPException(status_code=404, detail="Not found")
    if not FlutterwaveService.verify_webhook_signature(verif_hash):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    try:
        payload = await request.json()
        transaction_id = str(payload.get("data", {}).get("id", ""))
        verified = await FlutterwaveService.verify_provider_transaction(transaction_id)
        if str(verified.get("id", "")) != transaction_id:
            raise FlutterwaveError("Provider transaction identifier mismatch")
        attempt, accepted = FlutterwaveService.settle_verified(verified)
    except (ValueError, AttributeError, FlutterwaveError):
        logger.warning("Flutterwave webhook reconciliation failed", exc_info=True)
        raise HTTPException(status_code=503, detail="Payment verification is temporarily unavailable")
    if attempt and attempt.status == "SUCCESSFUL" and accepted:
        _publish_billing_event("billing.payment_created", attempt.invoice)
        from app.models.lab import LabOrder
        released_order = db_session.query(LabOrder).filter_by(
            invoice_id=attempt.invoice_id,
            facility_slug=attempt.facility_slug,
            status="PENDING",
        ).first()
        if released_order:
            from app.services.order_workflow_service import OrderWorkflowService
            OrderWorkflowService.record(
                facility_slug=attempt.facility_slug,
                patient_id=released_order.patient_id,
                order_type="lab",
                order_id=released_order.id,
                event_type="diagnostic_payment_cleared",
                status="PENDING",
                title="Diagnostic order ready",
                message="Payment cleared; the diagnostic order is ready for laboratory processing.",
                actor_id=attempt.requested_by_user_id,
                target_role="LAB_TECH",
                metadata={"invoice_id": attempt.invoice_id},
            )
            publish_tenant_event(
                event_type="lab_order.updated",
                facility_slug=attempt.facility_slug,
                branch_id=released_order.branch_id or released_order.department_id,
                roles=["ADMIN", "BRANCH_ADMIN", "DOCTOR", "NURSE", "LAB_TECH"],
                modules=["lab", "consultations", "records"],
                resource_id=released_order.id,
                payload={"patient_id": released_order.patient_id, "status": released_order.status},
            )
    if not accepted and not (attempt and attempt.status == "SUCCESSFUL"):
        logger.warning("Flutterwave transaction did not settle an invoice (reference=%s)", payload.get("data", {}).get("tx_ref"))
    return {"received": True}


@router.get("/flutterwave/status")
async def flutterwave_public_status(
    response: Response,
    tx_ref: str = Query(..., min_length=20, max_length=80, pattern=r"^HIS-[A-Za-z0-9]+$"),
):
    response.headers["Cache-Control"] = "no-store, private"
    attempt = db_session.query(PaymentAttempt).filter_by(tx_ref=tx_ref).first()
    if not attempt:
        raise HTTPException(status_code=404, detail="Payment status not found")
    state = attempt.status
    if state in {"PENDING", "INITIATING"} and attempt.expires_at < datetime.now(UTC).replace(tzinfo=None):
        state = "EXPIRED"
    return {"status": state if state in {"PENDING", "INITIATING", "CHECKOUT_UNKNOWN", "SUCCESSFUL", "FAILED", "REVIEW_REQUIRED", "EXPIRED"} else "PENDING"}


@router.get("/invoices", response_model=List[InvoiceResponse])
async def get_invoices(
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=100),
    patient_id: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    branch_id: Optional[str] = Query(None, max_length=36),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'DOCTOR', 'RECEPTIONIST', 'NURSE', 'BILLING')),
    db: Session = Depends(get_db)
):
    facility_slug = require_facility_slug(current_user)
    query = tenant_query(db_session, Invoice, current_user, branch_id)

    if patient_id:
        # Verify patient belongs to facility
        patient = db_session.query(Patient).filter_by(id=patient_id, facility_slug=facility_slug).first()
        if not patient:
            return []
        ensure_patient_branch_access(patient, current_user, branch_id)
        query = query.filter_by(patient_id=patient_id)
    elif status:
        query = query.filter_by(status=status)

    invoices = (
        query.order_by(Invoice.invoice_date.desc())
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )
    invoice_ids = [invoice.id for invoice in invoices]
    payments_by_invoice_id = {invoice_id: [] for invoice_id in invoice_ids}
    if invoice_ids:
        payments = (
            db_session.query(Payment)
            .join(Invoice, Invoice.id == Payment.invoice_id)
            .filter(
                Payment.invoice_id.in_(invoice_ids),
                Invoice.facility_slug == facility_slug,
            )
            .order_by(Payment.payment_date.desc())
            .all()
        )
        for payment in payments:
            payments_by_invoice_id.setdefault(payment.invoice_id, []).append(payment)

    return [_invoice_response(i, payments_by_invoice_id.get(i.id, [])) for i in invoices]


@router.post("/invoices", response_model=InvoiceResponse, status_code=status.HTTP_201_CREATED)
async def create_invoice(
    data: InvoiceCreate,
    response: Response,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'DOCTOR', 'RECEPTIONIST', 'BILLING')),
    db: Session = Depends(get_db)
):
    facility_slug = require_facility_slug(current_user)

    # Verify patient belongs to facility
    patient = db.query(Patient).filter_by(id=data.patient_id, facility_slug=facility_slug).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    branch_id = ensure_patient_branch_access(patient, current_user)

    idempotency_key = _require_idempotency_key(idempotency_key)
    try:
        invoice, created = BillingService.create_invoice(
            data.model_dump(),
            facility_slug=facility_slug,
            facility_id=current_user.facility_id,
            branch_id=branch_id or patient.branch_id or patient.department_id,
            department_id=branch_id or patient.department_id,
            idempotency_key=idempotency_key,
            payload_hash=_payload_hash(
                {
                    "facility_slug": facility_slug,
                    "patient_id": patient.id,
                    "invoice": data.model_dump(),
                }
            ),
        )
    except BillingIdempotencyConflictError:
        raise HTTPException(
            status_code=409,
            detail="Idempotency key was already used for another invoice",
        )
    if not created:
        response.status_code = status.HTTP_200_OK
        return _invoice_response(invoice)

    PatientNotificationService.create(
        facility_slug=facility_slug,
        patient=patient,
        notification_type="bill_created",
        title="Bill created",
        message=f"Your bill {invoice.invoice_number} has been created.",
        source_type="invoice",
        source_id=invoice.id,
        metadata={"invoice_number": invoice.invoice_number, "amount": float(invoice.total or 0)},
    )
    _publish_billing_event("billing.invoice_created", invoice)

    return _invoice_response(invoice)


@router.get("/invoices/{invoice_id}", response_model=InvoiceResponse)
async def get_invoice(
    invoice_id: str,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'DOCTOR', 'RECEPTIONIST', 'NURSE', 'BILLING')),
    db: Session = Depends(get_db)
):
    invoice = BillingService.get_invoice_by_id(invoice_id)
    require_tenant_row(invoice, current_user, "Invoice not found")
    _ensure_invoice_branch_access(invoice, current_user, db)

    return _invoice_response(invoice)


@router.post("/invoices/{invoice_id}/payments", response_model=PaymentResponse, status_code=status.HTTP_201_CREATED)
async def add_payment(
    invoice_id: str,
    data: PaymentCreate,
    response: Response,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'RECEPTIONIST', 'BILLING')),
    db: Session = Depends(get_db)
):
    facility_slug = require_facility_slug(current_user)
    invoice = BillingService.get_invoice_by_id(invoice_id)
    require_tenant_row(invoice, current_user, "Invoice not found")
    _ensure_invoice_branch_access(invoice, current_user, db)
    idempotency_key = _require_idempotency_key(idempotency_key)
    try:
        payment, created = BillingService.create_payment(
            invoice_id,
            data.model_dump(),
            facility_slug=facility_slug,
            idempotency_key=idempotency_key,
            payload_hash=_payload_hash(
                {
                    "facility_slug": facility_slug,
                    "invoice_id": invoice_id,
                    "payment": data.model_dump(),
                }
            ),
        )
    except BillingIdempotencyConflictError:
        raise HTTPException(
            status_code=409,
            detail="Idempotency key was already used for another payment",
        )
    except BillingValidationError as exc:
        status_code = 404 if str(exc) == "Invoice not found" else (
            409 if "payment attempt is active" in str(exc) else 400
        )
        raise HTTPException(status_code=status_code, detail=str(exc))

    if not created:
        response.status_code = status.HTTP_200_OK
        return _payment_response(payment)

    invoice = payment.invoice
    patient = db_session.query(Patient).filter_by(
        id=invoice.patient_id,
        facility_slug=facility_slug,
    ).first()
    if patient:
        PatientNotificationService.create(
            facility_slug=facility_slug,
            patient=patient,
            notification_type="payment_received",
            title="Payment received",
            message=f"Payment of {float(payment.amount or 0):,.2f} was received for {invoice.invoice_number}.",
            source_type="payment",
            source_id=payment.id,
            metadata={
                "invoice_id": invoice.id,
                "invoice_number": invoice.invoice_number,
                "amount": float(payment.amount or 0),
                "payment_method": payment.payment_method,
            },
        )
    _publish_billing_event("billing.payment_created", invoice, payment.id)
    from app.models.lab import LabOrder
    released_order = db.query(LabOrder).filter_by(
        invoice_id=invoice.id,
        facility_slug=facility_slug,
        status="PENDING",
    ).first()
    if released_order:
        from app.services.order_workflow_service import OrderWorkflowService
        OrderWorkflowService.record(
            facility_slug=facility_slug,
            patient_id=released_order.patient_id,
            order_type="lab",
            order_id=released_order.id,
            event_type="diagnostic_payment_cleared",
            status="PENDING",
            title="Diagnostic order ready",
            message="Payment cleared; the diagnostic order is ready for laboratory processing.",
            actor_id=current_user.id,
            target_role="LAB_TECH",
            metadata={"invoice_id": invoice.id},
        )
        publish_tenant_event(
            event_type="lab_order.updated",
            facility_slug=facility_slug,
            branch_id=released_order.branch_id or released_order.department_id,
            roles=["ADMIN", "BRANCH_ADMIN", "DOCTOR", "NURSE", "LAB_TECH"],
            modules=["lab", "consultations", "records"],
            resource_id=released_order.id,
            payload={"patient_id": released_order.patient_id, "status": released_order.status},
        )

    return _payment_response(payment)


@router.get("/invoices/{invoice_id}/payments", response_model=List[PaymentResponse])
async def get_invoice_payments(
    invoice_id: str,
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=100),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'DOCTOR', 'RECEPTIONIST', 'NURSE', 'BILLING')),
    db: Session = Depends(get_db)
):
    invoice = BillingService.get_invoice_by_id(invoice_id)
    require_tenant_row(invoice, current_user, "Invoice not found")
    _ensure_invoice_branch_access(invoice, current_user, db)

    payments = (
        db.query(Payment)
        .filter(Payment.invoice_id == invoice.id)
        .order_by(Payment.payment_date.desc())
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )
    return [_payment_response(payment) for payment in payments]


@router.post("/payments/{payment_id}/receipt", response_model=PaymentResponse)
async def upload_payment_receipt(
    payment_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'RECEPTIONIST', 'BILLING')),
    db: Session = Depends(get_db)
):
    payment = _get_payment_for_user(payment_id, current_user)
    updated = await ReceiptService.attach_receipt(payment, file)
    _publish_billing_event("billing.receipt_uploaded", updated.invoice, updated.id)
    return _payment_response(updated)


@router.get("/payments/{payment_id}/receipt")
async def download_payment_receipt(
    payment_id: str,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'RECEPTIONIST', 'BILLING')),
    db: Session = Depends(get_db)
):
    payment = _get_payment_for_user(payment_id, current_user)
    path = ReceiptService.get_receipt_file(payment)
    return FileResponse(
        path,
        media_type=payment.receipt_content_type or "application/octet-stream",
        filename=payment.receipt_original_name or "receipt",
        headers={"Cache-Control": "private, no-store"},
    )


@router.put("/invoices/{invoice_id}", response_model=InvoiceResponse)
async def update_invoice(
    invoice_id: str,
    data: InvoiceUpdate,
    current_user: User = Depends(role_required('ADMIN', 'BRANCH_ADMIN', 'BILLING')),
    db: Session = Depends(get_db)
):
    invoice = BillingService.get_invoice_by_id(invoice_id)
    require_tenant_row(invoice, current_user, "Invoice not found")
    _ensure_invoice_branch_access(invoice, current_user, db)

    from app.models.lab import LabOrder
    linked_order = db.query(LabOrder.id).filter_by(
        invoice_id=invoice.id,
        facility_slug=invoice.facility_slug,
    ).first()
    if linked_order:
        raise HTTPException(status_code=409, detail="Diagnostic invoices are immutable; manage changes through the diagnostic order workflow")

    updated_invoice = BillingService.update_invoice(invoice, data.model_dump(exclude_unset=True))
    _publish_billing_event("billing.invoice_updated", updated_invoice)

    return _invoice_response(updated_invoice)
