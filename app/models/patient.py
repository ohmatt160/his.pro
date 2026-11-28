from sqlalchemy import Column, String, Date, Text, JSON, ForeignKey, Boolean, DateTime, Index, Integer
from sqlalchemy.orm import relationship
from app.models.base_model import BaseModel


class Patient(BaseModel):
    """Patient model for storing medical records"""
    __tablename__ = 'patients'
    __table_args__ = (
        Index('idx_patients_facility_dept', 'facility_slug', 'department_id'),
        Index('idx_patients_facility_branch', 'facility_slug', 'branch_id'),
        Index('idx_patients_facility_created', 'facility_slug', 'created_at'),
        Index(
            'uq_patients_facility_registration_idempotency',
            'facility_slug',
            'registration_idempotency_key',
            unique=True,
        ),
    )

    first_name = Column(String(100), nullable=False)
    last_name = Column(String(100), nullable=False)
    date_of_birth = Column(Date, nullable=False)
    gender = Column(String(20))
    phone = Column(String(20))
    email = Column(String(120), index=True)
    address = Column(Text)
    blood_type = Column(String(5))
    medical_history = Column(JSON, default=dict)
    emergency_contact_name = Column(String(100))
    emergency_contact_phone = Column(String(20))
    registration_idempotency_key = Column(String(200), nullable=True)
    registration_payload_hash = Column(String(64), nullable=True)
    is_active = Column(Boolean, default=True)
    created_by = Column(String(36), ForeignKey('users.id'), index=True)
    facility_id = Column(String(36), ForeignKey('facilities.id'), nullable=True, index=True)
    facility_slug = Column(String(100), ForeignKey('facilities.slug'), nullable=True, index=True)
    department_id = Column(String(36), nullable=True, index=True)  # legacy clinic/department scope
    branch_id = Column(String(36), ForeignKey('branches.id'), nullable=True, index=True)

    # Relationships
    appointments = relationship('Appointment', backref='patient', lazy=True)

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    def to_dict(self):
        """Convert to dictionary with computed fields"""
        data = super().to_dict()
        data['full_name'] = self.full_name
        return data


class PatientPortalAccount(BaseModel):
    """Separate patient identity; never grants staff or clinician permissions."""
    __tablename__ = "patient_portal_accounts"
    __table_args__ = (
        Index("uq_patient_portal_account_patient", "patient_id", unique=True),
        Index("uq_patient_portal_account_facility_email", "facility_slug", "email", unique=True),
        Index("idx_patient_portal_account_facility_active", "facility_slug", "is_active"),
    )

    patient_id = Column(String(36), ForeignKey("patients.id"), nullable=False)
    facility_id = Column(String(36), ForeignKey("facilities.id"), nullable=False, index=True)
    facility_slug = Column(String(100), ForeignKey("facilities.slug"), nullable=False, index=True)
    email = Column(String(254), nullable=False)
    password_hash = Column(String(255), nullable=False)
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    email_notification_consent = Column(Boolean, nullable=False, default=False, server_default="0")
    sms_notification_consent = Column(Boolean, nullable=False, default=False, server_default="0")
    email_notification_consent_at = Column(DateTime, nullable=True)
    sms_notification_consent_at = Column(DateTime, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    last_login_at = Column(DateTime, nullable=True)


class PatientPortalInvitation(BaseModel):
    """Hashed, single-use enrollment secret issued by authenticated facility staff."""
    __tablename__ = "patient_portal_invitations"
    __table_args__ = (
        Index("uq_patient_portal_invitation_token_hash", "token_hash", unique=True),
        Index("idx_patient_portal_invitation_patient_expiry", "facility_slug", "patient_id", "expires_at"),
    )

    patient_id = Column(String(36), ForeignKey("patients.id"), nullable=False)
    facility_id = Column(String(36), ForeignKey("facilities.id"), nullable=False, index=True)
    facility_slug = Column(String(100), ForeignKey("facilities.slug"), nullable=False, index=True)
    issued_by_user_id = Column(String(36), ForeignKey("users.id"), nullable=False)
    token_hash = Column(String(64), nullable=False)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)


class PatientPortalPasswordReset(BaseModel):
    """Single-use hashed reset credentials, scoped to one portal account."""
    __tablename__ = "patient_portal_password_resets"
    __table_args__ = (
        Index("uq_patient_portal_password_reset_hash", "token_hash", unique=True),
        Index("idx_patient_portal_password_reset_account_expiry", "facility_id", "account_id", "expires_at"),
    )

    account_id = Column(String(36), ForeignKey("patient_portal_accounts.id"), nullable=False, index=True)
    patient_id = Column(String(36), ForeignKey("patients.id"), nullable=False, index=True)
    facility_id = Column(String(36), ForeignKey("facilities.id"), nullable=False, index=True)
    facility_slug = Column(String(100), ForeignKey("facilities.slug"), nullable=False, index=True)
    token_hash = Column(String(64), nullable=False)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)
