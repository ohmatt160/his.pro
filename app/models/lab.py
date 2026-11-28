from sqlalchemy import Column, String, Numeric, Boolean, DateTime, Text, ForeignKey, Index, Integer
from sqlalchemy.orm import relationship
from app.models.base_model import BaseModel


class LabTest(BaseModel):
    """Lab test definitions"""
    __tablename__ = 'lab_tests'
    __table_args__ = (
        Index(
            "uq_lab_tests_facility_code",
            "facility_slug",
            "code",
            unique=True,
        ),
        Index("idx_lab_tests_facility_active", "facility_slug", "is_active"),
    )

    name = Column(String(200), nullable=False)
    code = Column(String(50), nullable=False)
    facility_id = Column(String(36), ForeignKey('facilities.id'), nullable=True, index=True)
    facility_slug = Column(String(100), ForeignKey('facilities.slug'), nullable=True, index=True)
    description = Column(Text)
    category = Column(String(100))  # e.g., Blood, Urine, Radiology
    unit = Column(String(50))  # Unit of measurement
    reference_range = Column(String(100))  # Normal reference range
    price = Column(Numeric(10, 2), default=0)
    is_active = Column(Boolean, default=True)
    is_public = Column(Boolean, nullable=False, default=False, server_default="false")
    preparation_instructions = Column(Text)
    turnaround_hours = Column(Integer)
    currency = Column(String(3), nullable=False, default="NGN", server_default="NGN")

    # Relationships
    orders = relationship('LabOrder', backref='test', lazy=True)

    def to_dict(self):
        data = super().to_dict()
        if self.price:
            data['price'] = float(self.price)
        return data


class LabOrder(BaseModel):
    """Lab orders for patients"""
    __tablename__ = 'lab_orders'
    __table_args__ = (
        Index('idx_lab_orders_facility_dept', 'facility_slug', 'department_id'),
        Index('idx_lab_orders_facility_branch', 'facility_slug', 'branch_id'),
        Index('idx_lab_orders_status_facility', 'status', 'facility_slug'),
        Index('idx_lab_orders_facility_date', 'facility_slug', 'order_date'),
        Index('idx_lab_orders_facility_patient', 'facility_slug', 'patient_id'),
        Index(
            'uq_lab_orders_facility_idempotency',
            'facility_slug',
            'idempotency_key',
            unique=True,
        ),
        Index('uq_lab_orders_invoice_id', 'invoice_id', unique=True),
    )

    patient_id = Column(String(36), ForeignKey('patients.id'), nullable=False, index=True)
    test_id = Column(String(36), ForeignKey('lab_tests.id'), nullable=False)
    invoice_id = Column(String(36), ForeignKey('invoices.id'), nullable=True)
    price_snapshot = Column(Numeric(10, 2), nullable=True)
    currency_snapshot = Column(String(3), nullable=True)
    facility_id = Column(String(36), ForeignKey('facilities.id'), nullable=True, index=True)
    facility_slug = Column(String(100), ForeignKey('facilities.slug'), nullable=True, index=True)
    department_id = Column(String(36), nullable=True, index=True)
    branch_id = Column(String(36), ForeignKey('branches.id'), nullable=True, index=True)
    ordered_by = Column(String(36), ForeignKey('users.id'))
    performed_by = Column(String(36), ForeignKey('users.id'))
    status = Column(String(50), default='PENDING', index=True)  # AWAITING_PAYMENT, PENDING, COLLECTED, IN_PROGRESS, COMPLETED, CANCELLED
    priority = Column(String(20), default='ROUTINE')  # ROUTINE, URGENT, EMERGENCY
    notes = Column(Text)
    idempotency_key = Column(String(200), nullable=True)
    idempotency_payload_hash = Column(String(64), nullable=True)
    order_date = Column(DateTime, nullable=False, index=True)
    collection_date = Column(DateTime)
    completed_date = Column(DateTime)

    # Relationships
    results = relationship('LabResult', backref='order', lazy=True, cascade='all, delete-orphan')

    STATUSES = ['AWAITING_PAYMENT', 'PENDING', 'COLLECTED', 'IN_PROGRESS', 'RESULT_REVIEW', 'COMPLETED', 'CANCELLED']
    PRIORITIES = ['ROUTINE', 'URGENT', 'EMERGENCY']

    def to_dict(self):
        data = super().to_dict()
        if self.order_date:
            data['order_date'] = self.order_date.isoformat()
        if self.collection_date:
            data['collection_date'] = self.collection_date.isoformat()
        if self.completed_date:
            data['completed_date'] = self.completed_date.isoformat()
        return data


class LabResult(BaseModel):
    """Lab results for orders"""
    __tablename__ = 'lab_results'
    __table_args__ = (
        Index('uq_lab_results_order', 'order_id', unique=True),
    )

    order_id = Column(String(36), ForeignKey('lab_orders.id'), nullable=False, index=True)
    value = Column(String(100))
    is_abnormal = Column(Boolean, default=False)
    notes = Column(Text)
    result_date = Column(DateTime)
    status = Column(String(24), nullable=False, default="RELEASED", server_default="RELEASED")
    entered_by_user_id = Column(String(36), ForeignKey('users.id'), nullable=True)
    reviewed_by_user_id = Column(String(36), ForeignKey('users.id'), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    released_at = Column(DateTime, nullable=True)
    revision_number = Column(Integer, nullable=False, default=1, server_default="1")
    amendment_reason = Column(Text, nullable=True)

    STATUSES = ["DRAFT", "RELEASED", "AMENDED"]

    def to_dict(self):
        data = super().to_dict()
        if self.result_date:
            data['result_date'] = self.result_date.isoformat()
        return data


class LabResultRevision(BaseModel):
    """Append-only snapshots of results that have been released to care teams."""
    __tablename__ = 'lab_result_revisions'
    __table_args__ = (
        Index('uq_lab_result_revisions_version', 'result_id', 'revision_number', unique=True),
        Index('idx_lab_result_revisions_tenant_result', 'facility_slug', 'result_id'),
    )

    result_id = Column(String(36), ForeignKey('lab_results.id'), nullable=False)
    order_id = Column(String(36), ForeignKey('lab_orders.id'), nullable=False)
    facility_id = Column(String(36), ForeignKey('facilities.id'), nullable=False)
    facility_slug = Column(String(100), ForeignKey('facilities.slug'), nullable=False)
    revision_number = Column(Integer, nullable=False)
    value = Column(String(100))
    is_abnormal = Column(Boolean, nullable=False, default=False)
    notes = Column(Text)
    amendment_reason = Column(Text)
    entered_by_user_id = Column(String(36), ForeignKey('users.id'), nullable=True)
    released_by_user_id = Column(String(36), ForeignKey('users.id'), nullable=True)
    released_at = Column(DateTime, nullable=False)
