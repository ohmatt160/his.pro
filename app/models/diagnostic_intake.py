from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
)

from app.models.base_model import BaseModel


class PublicDiagnosticRequest(BaseModel):
    """Minimal, unverified public request; it is not a patient or clinical order."""

    __tablename__ = "public_diagnostic_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN ('RECEIVED', 'IN_REVIEW', 'ACCEPTED', 'DECLINED')",
            name="ck_public_diagnostic_request_status",
        ),
        CheckConstraint(
            "length(trim(full_name)) > 0",
            name="ck_public_diagnostic_request_name",
        ),
        CheckConstraint(
            "(email IS NOT NULL AND length(trim(email)) > 0) OR "
            "(phone IS NOT NULL AND length(trim(phone)) > 0)",
            name="ck_public_diagnostic_request_contact",
        ),
        Index(
            "uq_public_diagnostic_request_idempotency",
            "facility_slug",
            "idempotency_key",
            unique=True,
        ),
        Index(
            "idx_public_diagnostic_request_tenant_branch_status_created",
            "facility_id",
            "branch_id",
            "status",
            "created_at",
        ),
        Index(
            "idx_public_diagnostic_request_facility_created",
            "facility_slug",
            "created_at",
        ),
    )

    facility_id = Column(String(36), ForeignKey("facilities.id"), nullable=False)
    facility_slug = Column(String(100), ForeignKey("facilities.slug"), nullable=False)
    branch_id = Column(String(36), ForeignKey("branches.id"), nullable=True)
    lab_test_id = Column(String(36), ForeignKey("lab_tests.id"), nullable=False)
    full_name = Column(String(200), nullable=False)
    email = Column(String(254), nullable=True)
    phone = Column(String(30), nullable=True)
    preferred_date = Column(Date, nullable=True)
    price_snapshot = Column(Numeric(10, 2), nullable=True)
    currency_snapshot = Column(String(3), nullable=False)
    consent_version = Column(String(32), nullable=False)
    consent_at = Column(DateTime, nullable=False)
    status = Column(String(20), nullable=False, default="RECEIVED", server_default="RECEIVED")
    reviewed_by_user_id = Column(String(36), ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    review_note = Column(Text, nullable=True)
    idempotency_key = Column(String(200), nullable=False)
    payload_hash = Column(String(64), nullable=False)
