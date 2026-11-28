from sqlalchemy import Column, String, Numeric, Text, Boolean, DateTime, Date, Integer, ForeignKey, Index
from sqlalchemy.orm import relationship
from app.models.base_model import BaseModel


class Invoice(BaseModel):
    """Invoice for patient services"""
    __tablename__ = 'invoices'
    __table_args__ = (
        Index('idx_invoices_facility_dept', 'facility_slug', 'department_id'),
        Index('idx_invoices_facility_branch', 'facility_slug', 'branch_id'),
        Index('idx_invoices_status_facility', 'status', 'facility_slug'),
        Index('idx_invoices_facility_date', 'facility_slug', 'invoice_date'),
        Index('idx_invoices_facility_patient', 'facility_slug', 'patient_id'),
        Index(
            'uq_invoices_facility_idempotency',
            'facility_slug',
            'idempotency_key',
            unique=True,
        ),
    )

    patient_id = Column(String(36), ForeignKey('patients.id'), nullable=False, index=True)
    invoice_number = Column(String(50), unique=True, nullable=False)
    facility_id = Column(String(36), ForeignKey('facilities.id'), nullable=True, index=True)
    facility_slug = Column(String(100), ForeignKey('facilities.slug'), nullable=True, index=True)
    department_id = Column(String(36), nullable=True, index=True)
    branch_id = Column(String(36), ForeignKey('branches.id'), nullable=True, index=True)
    status = Column(String(50), default='PENDING', index=True)  # PENDING, PAID, PARTIAL, CANCELLED
    subtotal = Column(Numeric(10, 2), default=0)
    tax = Column(Numeric(10, 2), default=0)
    discount = Column(Numeric(10, 2), default=0)
    total = Column(Numeric(10, 2), default=0)
    currency = Column(String(3), nullable=False, default='NGN', server_default='NGN')
    notes = Column(Text)
    due_date = Column(Date)
    invoice_date = Column(DateTime, nullable=False, index=True)
    paid_date = Column(DateTime, index=True)
    idempotency_key = Column(String(200), nullable=True)
    idempotency_payload_hash = Column(String(64), nullable=True)

    # Relationships
    items = relationship('InvoiceItem', backref='invoice', lazy=True, cascade='all, delete-orphan')
    payments = relationship('Payment', backref='invoice', lazy=True, cascade='all, delete-orphan')

    STATUSES = ['PENDING', 'PAID', 'PARTIAL', 'CANCELLED']

    def calculate_total(self):
        """Calculate total from items"""
        self.subtotal = sum(item.total for item in self.items)
        self.total = self.subtotal + self.tax - self.discount
        return self.total

    def to_dict(self):
        data = super().to_dict()
        if self.subtotal:
            data['subtotal'] = float(self.subtotal)
        if self.tax:
            data['tax'] = float(self.tax)
        if self.discount:
            data['discount'] = float(self.discount)
        if self.total:
            data['total'] = float(self.total)
        if self.invoice_date:
            data['invoice_date'] = self.invoice_date.isoformat()
        if self.paid_date:
            data['paid_date'] = self.paid_date.isoformat()
        if self.due_date:
            data['due_date'] = self.due_date.isoformat()
        return data


class InvoiceItem(BaseModel):
    """Individual items in an invoice"""
    __tablename__ = 'invoice_items'

    invoice_id = Column(String(36), ForeignKey('invoices.id'), nullable=False, index=True)
    description = Column(String(500), nullable=False)
    quantity = Column(Integer, default=1)
    unit_price = Column(Numeric(10, 2), default=0)
    total = Column(Numeric(10, 2), default=0)

    def calculate_total(self):
        self.total = self.quantity * self.unit_price
        return self.total

    def to_dict(self):
        data = super().to_dict()
        if self.unit_price:
            data['unit_price'] = float(self.unit_price)
        if self.total:
            data['total'] = float(self.total)
        return data


class Payment(BaseModel):
    """Payment records"""
    __tablename__ = 'payments'
    __table_args__ = (
        Index(
            'uq_payments_invoice_idempotency',
            'invoice_id',
            'idempotency_key',
            unique=True,
        ),
        Index('uq_payments_provider_transaction', 'provider_transaction_id', unique=True),
    )

    invoice_id = Column(String(36), ForeignKey('invoices.id'), nullable=False)
    amount = Column(Numeric(10, 2), nullable=False)
    payment_method = Column(String(50))  # CASH, CARD, TRANSFER, INSURANCE
    provider = Column(String(32), nullable=False, default='MANUAL', server_default='MANUAL')
    provider_transaction_id = Column(String(100), nullable=True)
    reference_number = Column(String(100))
    notes = Column(Text)
    payment_date = Column(DateTime, nullable=False, index=True)
    receipt_filename = Column(String(255), nullable=True)
    receipt_original_name = Column(String(255), nullable=True)
    receipt_content_type = Column(String(100), nullable=True)
    receipt_size = Column(Integer, nullable=True)
    receipt_uploaded_at = Column(DateTime, nullable=True)
    idempotency_key = Column(String(200), nullable=True)
    idempotency_payload_hash = Column(String(64), nullable=True)

    PAYMENT_METHODS = ['CASH', 'CARD', 'TRANSFER', 'INSURANCE']

    def to_dict(self):
        data = super().to_dict()
        if self.amount:
            data['amount'] = float(self.amount)
        if self.payment_date:
            data['payment_date'] = self.payment_date.isoformat()
        return data


class PaymentAttempt(BaseModel):
    """Tenant-scoped, replay-safe record of a hosted payment checkout."""
    __tablename__ = 'payment_attempts'
    __table_args__ = (
        Index('uq_payment_attempts_tx_ref', 'tx_ref', unique=True),
        Index('uq_payment_attempts_idempotency', 'facility_id', 'idempotency_key', unique=True),
        Index('uq_payment_attempts_provider_transaction', 'provider_transaction_id', unique=True),
        Index('idx_payment_attempts_facility_invoice', 'facility_id', 'invoice_id'),
    )

    facility_id = Column(String(36), ForeignKey('facilities.id'), nullable=False)
    facility_slug = Column(String(100), ForeignKey('facilities.slug'), nullable=False)
    branch_id = Column(String(36), ForeignKey('branches.id'), nullable=True)
    invoice_id = Column(String(36), ForeignKey('invoices.id'), nullable=False)
    requested_by_user_id = Column(String(36), ForeignKey('users.id'), nullable=False)
    idempotency_key = Column(String(200), nullable=False)
    payload_hash = Column(String(64), nullable=False)
    tx_ref = Column(String(80), nullable=False)
    amount = Column(Numeric(10, 2), nullable=False)
    currency = Column(String(3), nullable=False)
    status = Column(String(24), nullable=False, default='INITIATING', server_default='INITIATING')
    checkout_url = Column(Text, nullable=True)
    provider_transaction_id = Column(String(100), nullable=True)
    failure_code = Column(String(64), nullable=True)
    expires_at = Column(DateTime, nullable=False)
    verified_at = Column(DateTime, nullable=True)

    invoice = relationship('Invoice', lazy='joined')


class InsuranceProvider(BaseModel):
    """Insurance providers"""
    __tablename__ = 'insurance_providers'

    name = Column(String(200), nullable=False)
    code = Column(String(50), unique=True, nullable=False)
    contact_number = Column(String(20))
    email = Column(String(120))
    address = Column(Text)
    is_active = Column(Boolean, default=True)

    def to_dict(self):
        return super().to_dict()


class InsuranceClaim(BaseModel):
    """Insurance claims"""
    __tablename__ = 'insurance_claims'

    invoice_id = Column(String(36), ForeignKey('invoices.id'), nullable=False)
    insurance_provider_id = Column(String(36), ForeignKey('insurance_providers.id'))
    policy_number = Column(String(100))
    claim_number = Column(String(50), unique=True)
    claimed_amount = Column(Numeric(10, 2), default=0)
    approved_amount = Column(Numeric(10, 2), default=0)
    status = Column(String(50), default='PENDING')  # PENDING, SUBMITTED, APPROVED, REJECTED
    claim_date = Column(DateTime)
    settlement_date = Column(DateTime)

    STATUSES = ['PENDING', 'SUBMITTED', 'APPROVED', 'REJECTED']

    def to_dict(self):
        data = super().to_dict()
        if self.claimed_amount:
            data['claimed_amount'] = float(self.claimed_amount)
        if self.approved_amount:
            data['approved_amount'] = float(self.approved_amount)
        if self.claim_date:
            data['claim_date'] = self.claim_date.isoformat()
        if self.settlement_date:
            data['settlement_date'] = self.settlement_date.isoformat()
        return data
