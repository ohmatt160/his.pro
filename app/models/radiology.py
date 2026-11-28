from datetime import datetime
from sqlalchemy import Column, String, Text, Boolean, DateTime, ForeignKey, Index, Integer, UniqueConstraint
from sqlalchemy.orm import relationship
from app.models.base_model import BaseModel


class Radiology(BaseModel):
    """Radiology model for managing imaging orders and results"""
    __tablename__ = 'radiology_orders'
    __table_args__ = (
        Index('idx_radiology_orders_facility_dept', 'facility_slug', 'department_id'),
        Index('idx_radiology_orders_facility_branch', 'facility_slug', 'branch_id'),
        Index('idx_radiology_orders_status_facility', 'status', 'facility_slug'),
        Index('idx_radiology_orders_facility_date', 'facility_slug', 'request_date'),
        Index('idx_radiology_orders_facility_patient', 'facility_slug', 'patient_id'),
    )

    patient_id = Column(String(36), ForeignKey('patients.id'), nullable=False, index=True)
    facility_id = Column(String(36), ForeignKey('facilities.id'), nullable=True, index=True)
    facility_slug = Column(String(100), ForeignKey('facilities.slug'), nullable=False, index=True)
    department_id = Column(String(36), nullable=True, index=True)
    branch_id = Column(String(36), ForeignKey('branches.id'), nullable=True, index=True)
    request_date = Column(DateTime, default=datetime.utcnow, index=True)
    modality = Column(String(50), nullable=False)  # X-ray/CT/MRI/Ultrasound
    body_part = Column(String(100), nullable=False)
    clinical_notes = Column(Text)
    status = Column(String(50), default='pending', index=True)  # pending/ordered/completed/cancelled
    requested_by = Column(String(36), ForeignKey('users.id'), nullable=False, index=True)
    radiologist_id = Column(String(36), ForeignKey('users.id'), nullable=True, index=True)
    report = Column(Text)
    report_date = Column(DateTime, nullable=True)
    report_status = Column(String(24), nullable=False, default="NONE", server_default="NONE")
    report_entered_by_user_id = Column(String(36), ForeignKey('users.id'), nullable=True)
    report_reviewed_by_user_id = Column(String(36), ForeignKey('users.id'), nullable=True)
    report_reviewed_at = Column(DateTime, nullable=True)
    report_revision_number = Column(Integer, nullable=False, default=0, server_default="0")
    report_amendment_reason = Column(Text, nullable=True)

    # Relationships
    patient = relationship('Patient', backref='radiology_orders', lazy=True)
    requester = relationship('User', foreign_keys=[requested_by], backref='radiology_requests', lazy=True)
    radiologist = relationship('User', foreign_keys=[radiologist_id], backref='radiology_reports', lazy=True)
    report_entered_by = relationship('User', foreign_keys=[report_entered_by_user_id], lazy=True)
    report_reviewed_by = relationship('User', foreign_keys=[report_reviewed_by_user_id], lazy=True)

    # Modalities
    MODALITIES = ['X-ray', 'CT', 'MRI', 'Ultrasound']

    # Statuses
    STATUSES = ['pending', 'ordered', 'completed', 'cancelled']

    def to_dict(self):
        """Convert to dictionary"""
        data = super().to_dict()
        return data


class RadiologyReportRevision(BaseModel):
    """Immutable snapshots of reports released to the care team."""
    __tablename__ = 'radiology_report_revisions'
    __table_args__ = (
        UniqueConstraint('order_id', 'revision_number', name='uq_radiology_report_revision_version'),
        Index('idx_radiology_report_revision_tenant_order', 'facility_slug', 'order_id'),
    )

    order_id = Column(String(36), ForeignKey('radiology_orders.id'), nullable=False)
    facility_id = Column(String(36), ForeignKey('facilities.id'), nullable=False)
    facility_slug = Column(String(100), ForeignKey('facilities.slug'), nullable=False)
    revision_number = Column(Integer, nullable=False)
    report = Column(Text, nullable=False)
    amendment_reason = Column(Text, nullable=True)
    entered_by_user_id = Column(String(36), ForeignKey('users.id'), nullable=True)
    released_by_user_id = Column(String(36), ForeignKey('users.id'), nullable=True)
    released_at = Column(DateTime, nullable=False)
