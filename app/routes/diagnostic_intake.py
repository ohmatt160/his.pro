"""Public diagnostic enquiry intake and tenant/branch-isolated review queue."""

from datetime import date
from decimal import Decimal
import hashlib
import json
import logging
import re

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.extensions import get_db
from app.models.branch import Branch
from app.models.diagnostic_intake import PublicDiagnosticRequest
from app.models.facility import Facility
from app.models.hospital_listing import HospitalListing
from app.models.lab import LabTest
from app.models.user import User
from app.models.base_model import utc_now
from app.services.audit_log_service import AuditLogService
from app.utils.branch_scope import tenant_query
from app.utils.dependencies import role_required
from app.utils.idempotency import require_idempotency_key
from app.utils.validators import Validators


logger = logging.getLogger(__name__)
router = APIRouter(tags=["diagnostic intake"])
CONSENT_VERSION = "diagnostic-intake-v1"


class PublicDiagnosticRequestCreate(BaseModel):
    lab_test_id: str = Field(..., min_length=1, max_length=36)
    branch_id: str | None = Field(None, max_length=36)
    full_name: str = Field(..., min_length=2, max_length=200)
    email: str | None = Field(None, max_length=254)
    phone: str | None = Field(None, max_length=30)
    preferred_date: date | None = None
    consent: bool = False


class PublicDiagnosticRequestAccepted(BaseModel):
    message: str


class DiagnosticRequestReview(BaseModel):
    status: str = Field(..., pattern="^(IN_REVIEW|ACCEPTED|DECLINED)$")
    review_note: str | None = Field(None, max_length=1000)


class DiagnosticRequestResponse(BaseModel):
    id: str
    branch_id: str | None
    lab_test_id: str
    service_name: str
    branch_name: str | None
    full_name: str
    email: str | None
    phone: str | None
    preferred_date: str | None
    price_snapshot: float | None
    currency_snapshot: str
    status: str
    review_note: str | None
    created_at: str
    reviewed_at: str | None


class DiagnosticRequestPage(BaseModel):
    items: list[DiagnosticRequestResponse]
    total: int
    page: int
    per_page: int
    pages: int


def _payload_hash(data: PublicDiagnosticRequestCreate, resolved_branch_id: str | None) -> str:
    payload = data.model_dump(mode="json")
    payload["branch_id"] = resolved_branch_id
    payload["email"] = (data.email or "").strip().lower() or None
    payload["phone"] = re.sub(r"[\s().-]", "", data.phone or "") or None
    payload["full_name"] = " ".join(data.full_name.split())
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _replay_or_conflict(db: Session, facility_slug: str, key: str, payload_hash: str):
    existing = db.query(PublicDiagnosticRequest).filter_by(
        facility_slug=facility_slug, idempotency_key=key
    ).first()
    if existing and existing.payload_hash != payload_hash:
        raise HTTPException(status_code=409, detail="Idempotency key was already used for a different request")
    return existing


@router.post(
    "/public/facilities/{facility_slug}/diagnostic-requests",
    response_model=PublicDiagnosticRequestAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_public_diagnostic_request(
    facility_slug: str,
    data: PublicDiagnosticRequestCreate,
    request: Request,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
):
    try:
        key = require_idempotency_key(idempotency_key)
    except HTTPException:
        raise
    facility = db.query(Facility).filter_by(
        slug=facility_slug, is_active=True, deletion_status="ACTIVE"
    ).first()
    if not facility:
        raise HTTPException(status_code=404, detail="Public diagnostic service is unavailable")
    listing = db.query(HospitalListing.id).filter_by(
        facility_slug=facility.slug, is_public=True
    ).first()
    if not listing:
        raise HTTPException(status_code=404, detail="Public diagnostic service is unavailable")
    test = db.query(LabTest).filter_by(
        id=data.lab_test_id, facility_id=facility.id, facility_slug=facility.slug,
        is_active=True, is_public=True,
    ).first()
    if not test:
        raise HTTPException(status_code=404, detail="Public diagnostic service is unavailable")

    active_branches = db.query(Branch).filter_by(
        facility_id=facility.id, facility_slug=facility.slug, is_active=True
    ).all()
    public_branches = [branch for branch in active_branches if branch.is_public]
    branch = None
    if active_branches:
        if not public_branches:
            raise HTTPException(status_code=404, detail="Public diagnostic service is unavailable")
        if data.branch_id:
            branch = next((row for row in public_branches if row.id == data.branch_id), None)
            if not branch:
                raise HTTPException(status_code=404, detail="Public diagnostic service is unavailable")
        elif len(public_branches) == 1:
            branch = public_branches[0]
        else:
            raise HTTPException(status_code=422, detail="Choose a public branch for this request")
    elif data.branch_id:
        raise HTTPException(status_code=404, detail="Public diagnostic service is unavailable")

    full_name = " ".join(Validators.sanitize_string(data.full_name).split())
    if len(full_name) < 2:
        raise HTTPException(status_code=422, detail="Enter a valid name")
    email = data.email.strip().lower() if data.email and data.email.strip() else None
    phone = re.sub(r"[\s().-]", "", data.phone or "") or None
    if email and not Validators.validate_email(email)[0]:
        raise HTTPException(status_code=422, detail="Enter a valid email address")
    if phone and not Validators.validate_phone(phone)[0]:
        raise HTTPException(status_code=422, detail="Enter a valid phone number")
    if not email and not phone:
        raise HTTPException(status_code=422, detail="Provide an email address or phone number")
    if not data.consent:
        raise HTTPException(status_code=422, detail="Consent is required to submit this request")
    if data.preferred_date and data.preferred_date < date.today():
        raise HTTPException(status_code=422, detail="Preferred date cannot be in the past")

    payload_hash = _payload_hash(data, branch.id if branch else None)
    replay = _replay_or_conflict(db, facility.slug, key, payload_hash)
    if replay:
        return PublicDiagnosticRequestAccepted(
            message="Your request was received. The facility will contact you to confirm next steps."
        )

    row = PublicDiagnosticRequest(
        facility_id=facility.id,
        facility_slug=facility.slug,
        branch_id=branch.id if branch else None,
        lab_test_id=test.id,
        full_name=full_name,
        email=email,
        phone=phone,
        preferred_date=data.preferred_date,
        price_snapshot=Decimal(str(test.price)) if test.price is not None else None,
        currency_snapshot=(test.currency or "NGN").upper(),
        consent_version=CONSENT_VERSION,
        consent_at=utc_now(),
        status="RECEIVED",
        idempotency_key=key,
        payload_hash=payload_hash,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        if _replay_or_conflict(db, facility.slug, key, payload_hash):
            return PublicDiagnosticRequestAccepted(
                message="Your request was received. The facility will contact you to confirm next steps."
            )
        raise HTTPException(status_code=409, detail="Request could not be recorded")

    AuditLogService.log_action(
        user_id=None,
        action="public_diagnostic_request.created",
        resource_type="public_diagnostic_request",
        resource_id=row.id,
        facility_id=facility.id,
        facility_slug=facility.slug,
        details={"lab_test_id": test.id, "branch_id": row.branch_id},
        request=request,
        session=db,
        commit=False,
        raise_on_error=True,
    )
    db.commit()
    return PublicDiagnosticRequestAccepted(
        message="Your request was received. The facility will contact you to confirm next steps."
    )


def _require_review_branch(user: User) -> None:
    if (user.role or "").upper() != "ADMIN" and not user.branch_id:
        raise HTTPException(status_code=403, detail="A branch assignment is required to review diagnostic requests")


@router.get("/diagnostic-intake/requests", response_model=DiagnosticRequestPage)
async def list_diagnostic_requests(
    request_status: str | None = Query(None, alias="status", pattern="^(RECEIVED|IN_REVIEW|ACCEPTED|DECLINED)$"),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=100),
    current_user: User = Depends(role_required("ADMIN", "BRANCH_ADMIN", "RECEPTIONIST")),
    db: Session = Depends(get_db),
):
    _require_review_branch(current_user)
    query = tenant_query(db, PublicDiagnosticRequest, current_user).filter(
        PublicDiagnosticRequest.facility_id == current_user.facility_id
    )
    if request_status:
        query = query.filter(PublicDiagnosticRequest.status == request_status)
    total = query.count()
    rows = query.order_by(PublicDiagnosticRequest.created_at.desc(), PublicDiagnosticRequest.id.desc()) \
        .offset((page - 1) * per_page).limit(per_page).all()
    test_ids = {row.lab_test_id for row in rows}
    branch_ids = {row.branch_id for row in rows if row.branch_id}
    test_names = dict(db.query(LabTest.id, LabTest.name).filter(
        LabTest.facility_id == current_user.facility_id, LabTest.id.in_(test_ids)
    ).all()) if test_ids else {}
    # Return stable service labels without an unscoped lookup.
    branches = dict(db.query(Branch.id, Branch.name).filter(
        Branch.facility_id == current_user.facility_id, Branch.id.in_(branch_ids)
    ).all()) if branch_ids else {}
    items = [DiagnosticRequestResponse(
        id=str(row.id), branch_id=str(row.branch_id) if row.branch_id else None,
        lab_test_id=str(row.lab_test_id),
        service_name=test_names.get(row.lab_test_id, "Diagnostic service"),
        branch_name=branches.get(row.branch_id) if row.branch_id else None,
        full_name=row.full_name, email=row.email, phone=row.phone,
        preferred_date=row.preferred_date.isoformat() if row.preferred_date else None,
        price_snapshot=float(row.price_snapshot) if row.price_snapshot is not None else None,
        currency_snapshot=row.currency_snapshot, status=row.status, review_note=row.review_note,
        created_at=row.created_at.isoformat() if row.created_at else "",
        reviewed_at=row.reviewed_at.isoformat() if row.reviewed_at else None,
    ) for row in rows]
    return DiagnosticRequestPage(
        items=items, total=total, page=page, per_page=per_page,
        pages=(total + per_page - 1) // per_page,
    )


@router.post("/diagnostic-intake/requests/{request_id}/review", response_model=DiagnosticRequestResponse)
async def review_diagnostic_request(
    request_id: str,
    data: DiagnosticRequestReview,
    request: Request,
    current_user: User = Depends(role_required("ADMIN", "BRANCH_ADMIN", "RECEPTIONIST")),
    db: Session = Depends(get_db),
):
    _require_review_branch(current_user)
    query = tenant_query(db, PublicDiagnosticRequest, current_user).filter(
        PublicDiagnosticRequest.facility_id == current_user.facility_id,
        PublicDiagnosticRequest.id == request_id,
    )
    row = query.with_for_update().first()
    if not row:
        raise HTTPException(status_code=404, detail="Diagnostic request not found")
    if row.status not in {"RECEIVED", "IN_REVIEW"}:
        raise HTTPException(status_code=409, detail="This diagnostic request has already been closed")
    if data.status == "DECLINED" and not (data.review_note or "").strip():
        raise HTTPException(status_code=422, detail="A reason is required when declining a request")

    old_status = row.status
    row.status = data.status
    row.reviewed_by_user_id = str(current_user.id)
    row.reviewed_at = utc_now()
    row.review_note = " ".join(data.review_note.split()) if data.review_note else None
    db.add(row)
    AuditLogService.log_action(
        user_id=str(current_user.id),
        action="public_diagnostic_request.reviewed",
        resource_type="public_diagnostic_request",
        resource_id=row.id,
        facility_id=current_user.facility_id,
        facility_slug=current_user.facility_slug,
        details={"branch_id": row.branch_id, "from_status": old_status, "to_status": row.status},
        request=request,
        session=db,
        commit=False,
        raise_on_error=True,
    )
    db.commit()
    test = db.query(LabTest).filter_by(
        id=row.lab_test_id, facility_id=current_user.facility_id,
        facility_slug=current_user.facility_slug,
    ).first()
    branch = db.query(Branch).filter_by(
        id=row.branch_id, facility_id=current_user.facility_id,
    ).first() if row.branch_id else None
    return DiagnosticRequestResponse(
        id=str(row.id), branch_id=str(row.branch_id) if row.branch_id else None,
        lab_test_id=str(row.lab_test_id), service_name=test.name if test else "Diagnostic service",
        branch_name=branch.name if branch else None,
        full_name=row.full_name, email=row.email, phone=row.phone,
        preferred_date=row.preferred_date.isoformat() if row.preferred_date else None,
        price_snapshot=float(row.price_snapshot) if row.price_snapshot is not None else None,
        currency_snapshot=row.currency_snapshot, status=row.status, review_note=row.review_note,
        created_at=row.created_at.isoformat() if row.created_at else "",
        reviewed_at=row.reviewed_at.isoformat() if row.reviewed_at else None,
    )
