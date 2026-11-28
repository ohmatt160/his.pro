"""Patient-owned, read-only access to explicitly released diagnostic results."""

import hashlib
import os
import secrets
import html
from datetime import date, timedelta
from urllib.parse import urlsplit

import jwt
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import and_, func, or_
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import get_db
from app.middleware.jwt import JWT_ALGORITHM, JWT_SECRET_KEY, verify_token, utc_now
from app.models.facility import Facility
from app.models.lab import LabOrder, LabResult, LabTest
from app.models.patient import Patient, PatientPortalAccount, PatientPortalInvitation, PatientPortalPasswordReset
from app.models.radiology import Radiology, RadiologyReportRevision
from app.models.user import User
from app.services.audit_log_service import AuditLogService
from app.services.email_service import EmailService
from app.utils.branch_scope import ensure_patient_branch_access, require_tenant_row
from app.utils.dependencies import role_required, security
from app.utils.validators import Validators


router = APIRouter(prefix="/patient-portal", tags=["patient portal"])


class InvitationResponse(BaseModel):
    enrollment_token: str
    expires_at: str
    enrollment_url: str | None = None


class InvitationIssue(BaseModel):
    identity_verified: bool = False
    contact_verified: bool = False
    guardian_verified: bool = False


class EnrollmentRequest(BaseModel):
    token: str = Field(..., min_length=32, max_length=200)
    password: str = Field(..., min_length=8, max_length=128)


class LoginRequest(BaseModel):
    facility_slug: str = Field(..., min_length=1, max_length=100)
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=128)


class PasswordResetRequest(BaseModel):
    facility_slug: str = Field(..., min_length=1, max_length=100)
    email: str = Field(..., min_length=3, max_length=254)


class PasswordResetConfirm(BaseModel):
    token: str = Field(..., min_length=32, max_length=200)
    password: str = Field(..., min_length=8, max_length=128)


class NotificationPreferencesUpdate(BaseModel):
    email_notifications: bool
    sms_notifications: bool


class NotificationPreferencesResponse(BaseModel):
    email_notifications: bool
    sms_notifications: bool


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class PatientResultResponse(BaseModel):
    id: str
    order_id: str
    kind: str
    test_name: str
    report: str | None = None
    value: str | None
    unit: str | None
    reference_range: str | None
    is_abnormal: bool
    result_date: str | None
    released_at: str | None
    revision_number: int


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _send_patient_portal_reset_email(recipient: str, reset_url: str) -> None:
    subject = "Reset your HIS.Pro patient portal password"
    body = (
        "A password reset was requested for your HIS.Pro patient portal.\n\n"
        f"Use this one-time link within 15 minutes: {reset_url}\n\n"
        "If you did not request this, you can ignore this email."
    )
    html_body = (
        "<p>A password reset was requested for your HIS.Pro patient portal.</p>"
        f'<p><a href="{html.escape(reset_url, quote=True)}">Reset password</a></p>'
        "<p>This one-time link expires in 15 minutes. If you did not request this, ignore this email.</p>"
    )
    EmailService.send_email(recipient, subject, body, html_body)


def _safe_public_origin() -> str:
    origin = os.getenv("PUBLIC_APP_ORIGIN", "").strip().rstrip("/")
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return ""
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        return ""
    if parsed.query or parsed.fragment:
        return ""
    app_env = (os.getenv("APP_ENV") or os.getenv("FLASK_ENV", "development")).lower()
    if app_env in {"production", "staging"} and parsed.scheme != "https":
        return ""
    return origin


@router.post("/invitations/{patient_id}", response_model=InvitationResponse)
async def create_patient_invitation(
    patient_id: str,
    attestation: InvitationIssue,
    request: Request,
    current_user: User = Depends(role_required("ADMIN", "BRANCH_ADMIN", "RECEPTIONIST")),
    db: Session = Depends(get_db),
):
    facility_slug = current_user.facility_slug
    if not facility_slug:
        raise HTTPException(status_code=403, detail="Facility access required")
    if (current_user.role or "").upper() == "BRANCH_ADMIN" and not current_user.branch_id:
        raise HTTPException(status_code=403, detail="A branch assignment is required to issue patient access")
    if not current_user.facility_id:
        raise HTTPException(status_code=403, detail="Facility access required")
    patient = db.query(Patient).filter_by(
        id=patient_id, facility_id=current_user.facility_id,
        facility_slug=facility_slug, is_active=True,
    ).first()
    require_tenant_row(patient, current_user, "Patient not found")
    ensure_patient_branch_access(patient, current_user)
    if not patient.email:
        raise HTTPException(status_code=409, detail="Add a patient email after verifying their identity before creating portal access")
    valid_email, _ = Validators.validate_email(patient.email)
    if not valid_email:
        raise HTTPException(status_code=409, detail="A valid, verified patient or guardian email is required")
    if not attestation.identity_verified or not attestation.contact_verified:
        raise HTTPException(status_code=422, detail="Verify the patient's identity and email contact before issuing access")
    if patient.date_of_birth:
        try:
            adulthood_date = patient.date_of_birth.replace(year=patient.date_of_birth.year + 18)
        except ValueError:
            adulthood_date = date(patient.date_of_birth.year + 18, 2, 28)
        if adulthood_date > utc_now().date() and not attestation.guardian_verified:
            raise HTTPException(status_code=422, detail="A verified parent or legal guardian must request access for a minor")

    account = db.query(PatientPortalAccount).filter_by(patient_id=patient.id).first()
    if account:
        raise HTTPException(status_code=409, detail="Patient portal access is already active")
    email_account = db.query(PatientPortalAccount.id).filter_by(
        facility_slug=facility_slug, email=patient.email.strip().lower()
    ).first()
    if email_account:
        raise HTTPException(status_code=409, detail="This email already belongs to a patient portal account at this facility")

    now = utc_now()
    db.query(PatientPortalInvitation).filter_by(
        patient_id=patient.id, facility_slug=facility_slug, used_at=None, revoked_at=None
    ).filter(PatientPortalInvitation.expires_at > now).update(
        {PatientPortalInvitation.revoked_at: now}, synchronize_session=False
    )
    secret = secrets.token_urlsafe(36)
    expires_at = now + timedelta(minutes=30)
    invitation = PatientPortalInvitation(
        patient_id=patient.id,
        facility_id=str(current_user.facility_id),
        facility_slug=facility_slug,
        issued_by_user_id=str(current_user.id),
        token_hash=_token_hash(secret),
        expires_at=expires_at,
    )
    db.add(invitation)
    db.flush()
    AuditLogService.log_action(
        user_id=str(current_user.id), action="patient_portal.invitation_created",
        resource_type="patient_portal_invitation", resource_id=invitation.id,
        facility_id=current_user.facility_id, facility_slug=facility_slug,
        details={"patient_id": patient.id, "expires_at": expires_at.isoformat()},
        request=request, session=db, commit=False, raise_on_error=True,
    )
    db.commit()
    origin = _safe_public_origin()
    url = f"{origin}/{facility_slug}/patient-portal#token={secret}" if origin else None
    return InvitationResponse(enrollment_token=secret, expires_at=expires_at.isoformat(), enrollment_url=url)


@router.post("/enroll", status_code=201)
async def enroll_patient(request_data: EnrollmentRequest, db: Session = Depends(get_db)):
    now = utc_now()
    invitation = db.query(PatientPortalInvitation).filter_by(
        token_hash=_token_hash(request_data.token), used_at=None, revoked_at=None
    ).with_for_update().first()
    if not invitation or invitation.expires_at <= now:
        raise HTTPException(status_code=400, detail="Enrollment link is invalid or expired")
    patient = db.query(Patient).filter_by(
        id=invitation.patient_id, facility_id=invitation.facility_id,
        facility_slug=invitation.facility_slug, is_active=True,
    ).first()
    facility = db.query(Facility).filter_by(
        id=invitation.facility_id, slug=invitation.facility_slug, is_active=True,
    ).first()
    if not patient or not facility or not patient.email:
        raise HTTPException(status_code=400, detail="Enrollment link is invalid or expired")
    if db.query(PatientPortalAccount.id).filter_by(patient_id=patient.id).first():
        invitation.revoked_at = now
        db.commit()
        raise HTTPException(status_code=409, detail="Patient portal account already exists")
    valid, message = Validators.validate_password(request_data.password)
    if not valid:
        raise HTTPException(status_code=422, detail=message)

    invitation.used_at = now
    account = PatientPortalAccount(
        patient_id=patient.id, facility_id=facility.id, facility_slug=facility.slug,
        email=patient.email.strip().lower(),
        password_hash=generate_password_hash(request_data.password, method="pbkdf2:sha256", salt_length=16),
        is_active=True,
    )
    db.add(account)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=409, detail="Portal account could not be created")
    return {"message": "Patient portal access is ready. Sign in using the email on the patient record."}


@router.post("/login", response_model=LoginResponse)
async def patient_login(data: LoginRequest, db: Session = Depends(get_db)):
    valid_email, _ = Validators.validate_email(data.email)
    if not valid_email:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    facility = db.query(Facility).filter_by(slug=data.facility_slug, is_active=True).first()
    account = None
    if facility:
        account = db.query(PatientPortalAccount).filter_by(
            facility_id=facility.id, facility_slug=facility.slug,
            email=str(data.email).strip().lower(), is_active=True,
        ).first()
    if not account or not check_password_hash(account.password_hash, data.password):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    patient = db.query(Patient).filter_by(
        id=account.patient_id, facility_id=facility.id, facility_slug=facility.slug, is_active=True,
    ).first()
    if not patient:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    now = utc_now()
    expires = now + timedelta(minutes=10)
    token = jwt.encode({
        "sub": account.id,
        "pid": patient.id,
        "tid": facility.id,
        "facility_slug": facility.slug,
        "type": "patient_access",
        "ver": int(account.token_version or 0),
        "iat": now,
        "exp": expires,
        "jti": secrets.token_urlsafe(24),
    }, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)
    account.last_login_at = now
    db.add(account)
    db.commit()
    return LoginResponse(access_token=token, expires_in=600)


@router.post("/password-reset/request")
async def request_patient_password_reset(
    data: PasswordResetRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Request a single-use reset without revealing whether an account exists."""
    response_message = "If portal access matches that information, a reset link will be sent shortly."
    valid_email, _ = Validators.validate_email(data.email)
    if not valid_email:
        return {"message": response_message}
    facility_slug = data.facility_slug.strip().lower()
    email = data.email.strip().lower()
    facility = db.query(Facility).filter_by(slug=facility_slug, is_active=True).first()
    account = db.query(PatientPortalAccount).filter_by(
        facility_id=facility.id if facility else None,
        facility_slug=facility_slug,
        email=email,
        is_active=True,
    ).first() if facility else None
    patient = db.query(Patient).filter_by(
        id=account.patient_id if account else None,
        facility_id=facility.id if facility else None,
        facility_slug=facility_slug,
        email=email,
        is_active=True,
    ).first() if account and facility else None
    origin = os.getenv("PUBLIC_APP_ORIGIN", "").strip().rstrip("/")
    if not account or not patient or not origin:
        return {"message": response_message}

    now = utc_now()
    db.query(PatientPortalPasswordReset).filter_by(
        account_id=account.id, facility_id=facility.id, used_at=None, revoked_at=None,
    ).filter(PatientPortalPasswordReset.expires_at > now).update(
        {PatientPortalPasswordReset.revoked_at: now}, synchronize_session=False,
    )
    token = secrets.token_urlsafe(36)
    reset = PatientPortalPasswordReset(
        account_id=account.id,
        patient_id=patient.id,
        facility_id=facility.id,
        facility_slug=facility.slug,
        token_hash=_token_hash(token),
        expires_at=now + timedelta(minutes=15),
    )
    db.add(reset)
    db.commit()
    reset_url = f"{origin}/{facility.slug}/patient-portal#reset={token}"
    background_tasks.add_task(_send_patient_portal_reset_email, email, reset_url)
    return {"message": response_message}


@router.post("/password-reset/confirm")
async def confirm_patient_password_reset(data: PasswordResetConfirm, request: Request, db: Session = Depends(get_db)):
    valid, message = Validators.validate_password(data.password)
    if not valid:
        raise HTTPException(status_code=422, detail=message)
    now = utc_now()
    reset = db.query(PatientPortalPasswordReset).filter_by(
        token_hash=_token_hash(data.token), used_at=None, revoked_at=None,
    ).filter(PatientPortalPasswordReset.expires_at > now).with_for_update().first()
    if not reset:
        raise HTTPException(status_code=400, detail="Reset link is invalid or expired")
    account = db.query(PatientPortalAccount).filter_by(
        id=reset.account_id, patient_id=reset.patient_id,
        facility_id=reset.facility_id, facility_slug=reset.facility_slug,
        is_active=True,
    ).with_for_update().first()
    patient = db.query(Patient).filter_by(
        id=reset.patient_id, facility_id=reset.facility_id,
        facility_slug=reset.facility_slug, is_active=True,
    ).first()
    facility = db.query(Facility).filter_by(
        id=reset.facility_id, slug=reset.facility_slug, is_active=True,
    ).first()
    if not account or not patient or not facility:
        raise HTTPException(status_code=400, detail="Reset link is invalid or expired")
    account.password_hash = generate_password_hash(data.password, method="pbkdf2:sha256", salt_length=16)
    account.token_version = int(account.token_version or 0) + 1
    reset.used_at = now
    db.query(PatientPortalPasswordReset).filter_by(
        account_id=account.id, facility_id=account.facility_id, used_at=None, revoked_at=None,
    ).filter(PatientPortalPasswordReset.id != reset.id).update(
        {PatientPortalPasswordReset.revoked_at: now}, synchronize_session=False,
    )
    AuditLogService.log_action(
        user_id=None, action="patient_portal.password_reset_completed",
        resource_type="patient_portal_account", resource_id=account.id,
        facility_id=facility.id, facility_slug=facility.slug,
        details={"patient_id": patient.id}, request=request, session=db,
        commit=False, raise_on_error=True,
    )
    db.add_all([account, reset])
    db.commit()
    return {"message": "Your patient portal password has been reset. Sign in with your new password."}


def get_patient_account(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    db: Session = Depends(get_db),
) -> PatientPortalAccount:
    if not credentials or not credentials.credentials:
        raise HTTPException(status_code=401, detail="Patient sign-in required")
    try:
        token_data = verify_token(credentials.credentials, token_type="patient_access")
    except HTTPException:
        raise HTTPException(status_code=401, detail="Patient sign-in required")
    account = db.query(PatientPortalAccount).filter_by(
        id=token_data.get("sub"), patient_id=token_data.get("pid"),
        facility_id=token_data.get("tid"), facility_slug=token_data.get("facility_slug"), is_active=True,
    ).first()
    if not account:
        raise HTTPException(status_code=401, detail="Patient sign-in required")
    if int(token_data.get("ver", 0)) != int(account.token_version or 0):
        raise HTTPException(status_code=401, detail="Patient sign-in required")
    patient = db.query(Patient).filter_by(
        id=account.patient_id, facility_id=account.facility_id,
        facility_slug=account.facility_slug, is_active=True,
    ).first()
    facility = db.query(Facility).filter_by(
        id=account.facility_id, slug=account.facility_slug, is_active=True,
    ).first()
    if not patient or not facility:
        raise HTTPException(status_code=401, detail="Patient sign-in required")
    return account


@router.get("/preferences", response_model=NotificationPreferencesResponse)
async def get_patient_notification_preferences(
    account: PatientPortalAccount = Depends(get_patient_account),
):
    return NotificationPreferencesResponse(
        email_notifications=bool(account.email_notification_consent),
        sms_notifications=bool(account.sms_notification_consent),
    )


@router.put("/preferences", response_model=NotificationPreferencesResponse)
async def update_patient_notification_preferences(
    data: NotificationPreferencesUpdate,
    request: Request,
    account: PatientPortalAccount = Depends(get_patient_account),
    db: Session = Depends(get_db),
):
    now = utc_now()
    account.email_notification_consent = data.email_notifications
    account.sms_notification_consent = data.sms_notifications
    account.email_notification_consent_at = now if data.email_notifications else None
    account.sms_notification_consent_at = now if data.sms_notifications else None
    AuditLogService.log_action(
        user_id=None, action="patient_portal.notification_preferences_updated",
        resource_type="patient_portal_account", resource_id=account.id,
        facility_id=account.facility_id, facility_slug=account.facility_slug,
        details={"email_notifications": data.email_notifications, "sms_notifications": data.sms_notifications},
        request=request, session=db, commit=False, raise_on_error=True,
    )
    db.add(account)
    db.commit()
    return NotificationPreferencesResponse(
        email_notifications=data.email_notifications,
        sms_notifications=data.sms_notifications,
    )


@router.get("/results", response_model=list[PatientResultResponse])
async def get_patient_results(
    request: Request,
    account: PatientPortalAccount = Depends(get_patient_account),
    db: Session = Depends(get_db),
):
    rows = db.query(LabResult, LabOrder, LabTest).join(
        LabOrder, LabOrder.id == LabResult.order_id
    ).join(LabTest, LabTest.id == LabOrder.test_id).filter(
        LabResult.status.in_(["RELEASED", "AMENDED"]),
        LabOrder.patient_id == account.patient_id,
        LabOrder.facility_id == account.facility_id,
        LabOrder.facility_slug == account.facility_slug,
        LabOrder.status == "COMPLETED",
    ).order_by(LabResult.released_at.desc(), LabResult.id.desc()).limit(100).all()
    results = [PatientResultResponse(
        id=str(result.id), order_id=str(order.id), kind="LAB", test_name=test.name,
        value=result.value, unit=test.unit, reference_range=test.reference_range,
        is_abnormal=bool(result.is_abnormal),
        result_date=result.result_date.isoformat() if result.result_date else None,
        released_at=result.released_at.isoformat() if result.released_at else None,
        revision_number=result.revision_number,
    ) for result, order, test in rows]

    imaging_orders = db.query(Radiology).filter(
        Radiology.patient_id == account.patient_id,
        Radiology.facility_id == account.facility_id,
        Radiology.facility_slug == account.facility_slug,
        Radiology.status != "cancelled",
        or_(
            Radiology.report_status == "RELEASED",
            and_(Radiology.report_status == "NONE", Radiology.report.isnot(None)),
            and_(Radiology.report_status == "DRAFT", Radiology.report_revision_number > 0),
        ),
    ).order_by(Radiology.report_date.desc(), Radiology.id.desc()).limit(100).all()
    amendment_order_ids = [
        str(order.id) for order in imaging_orders if order.report_status == "DRAFT"
    ]
    latest_revisions = {}
    if amendment_order_ids:
        latest_revision = db.query(
            RadiologyReportRevision.order_id,
            func.max(RadiologyReportRevision.revision_number).label("latest_revision"),
        ).filter(
            RadiologyReportRevision.facility_id == account.facility_id,
            RadiologyReportRevision.facility_slug == account.facility_slug,
            RadiologyReportRevision.order_id.in_(amendment_order_ids),
        ).group_by(RadiologyReportRevision.order_id).subquery()
        latest_revisions = {
            str(revision.order_id): revision
            for revision in db.query(RadiologyReportRevision).join(
                latest_revision,
                and_(
                    RadiologyReportRevision.order_id == latest_revision.c.order_id,
                    RadiologyReportRevision.revision_number == latest_revision.c.latest_revision,
                ),
            ).all()
        }
    for order in imaging_orders:
        revision = latest_revisions.get(str(order.id)) if order.report_status == "DRAFT" else None
        report = revision.report if revision else order.report
        if not report:
            continue
        released_at = revision.released_at if revision else (order.report_reviewed_at or order.report_date)
        results.append(PatientResultResponse(
            id=str(revision.id if revision else order.id), order_id=str(order.id),
            kind="RADIOLOGY", test_name=f"{order.modality} · {order.body_part}",
            report=report, value=None, unit=None, reference_range=None,
            is_abnormal=False, result_date=order.report_date.isoformat() if order.report_date else None,
            released_at=released_at.isoformat() if released_at else None,
            revision_number=revision.revision_number if revision else max(int(order.report_revision_number or 1), 1),
        ))
    results.sort(key=lambda item: item.released_at or "", reverse=True)
    results = results[:100]
    AuditLogService.log_action(
        user_id=None, action="patient_portal.results_accessed",
        resource_type="patient", resource_id=account.patient_id,
        facility_id=account.facility_id, facility_slug=account.facility_slug,
        details={"portal_account_id": account.id, "result_count": len(results)},
        request=request, session=db, commit=False, raise_on_error=True,
    )
    return results
