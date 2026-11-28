from typing import Optional

from pydantic import BaseModel, Field


class LabTestCreate(BaseModel):
    name: str = Field(..., max_length=100)
    code: str = Field(..., max_length=50)
    description: Optional[str] = Field(None)
    category: Optional[str] = Field(None, max_length=50)
    unit: Optional[str] = Field(None, max_length=20)
    reference_range: Optional[str] = Field(None)
    price: Optional[float] = Field(None, ge=0)
    is_public: bool = False
    preparation_instructions: Optional[str] = Field(None, max_length=2000)
    turnaround_hours: Optional[int] = Field(None, ge=1, le=720)
    currency: str = Field("NGN", min_length=3, max_length=3, pattern="^[A-Z]{3}$")


class LabTestResponse(BaseModel):
    id: str
    name: str
    code: str
    description: Optional[str]
    category: Optional[str]
    unit: Optional[str]
    reference_range: Optional[str]
    price: Optional[float]
    is_active: bool
    is_public: bool = False
    preparation_instructions: Optional[str] = None
    turnaround_hours: Optional[int] = None
    currency: str = "NGN"
    created_at: str
    updated_at: Optional[str]


class LabOrderCreate(BaseModel):
    patient_id: str = Field(...)
    test_id: str = Field(...)
    priority: Optional[str] = Field(None, pattern="^(ROUTINE|URGENT|STAT)$")
    notes: Optional[str] = Field(None)
    order_date: Optional[str] = Field(None)
    department_id: Optional[str] = Field(None, max_length=36)
    branch_id: Optional[str] = Field(None, max_length=36)


class LabOrderUpdate(BaseModel):
    status: Optional[str] = Field(None, pattern="^(PENDING|COLLECTED|IN_PROGRESS|COMPLETED|CANCELLED)$")


class LabResultResponse(BaseModel):
    id: str
    order_id: str
    entered_by: Optional[str]
    value: Optional[str]
    is_abnormal: Optional[bool]
    notes: Optional[str]
    status: str = "RELEASED"
    revision_number: int = 1
    reviewed_by: Optional[str] = None
    released_at: Optional[str] = None
    created_at: str
    updated_at: Optional[str]


class LabOrderResponse(BaseModel):
    id: str
    patient_id: str
    test_id: str
    ordered_by: str
    status: str
    priority: Optional[str]
    notes: Optional[str]
    completed_at: Optional[str]
    facility_slug: Optional[str]
    department_id: Optional[str] = None
    branch_id: Optional[str] = None
    price_snapshot: Optional[float] = None
    currency_snapshot: Optional[str] = None
    invoice_id: Optional[str] = None
    result: Optional[LabResultResponse] = None
    created_at: str
    updated_at: Optional[str]


class LabResultCreate(BaseModel):
    value: Optional[str] = Field(None, max_length=100)
    is_abnormal: Optional[bool] = Field(False)
    notes: Optional[str] = Field(None, max_length=4000)


class LabResultAmendment(LabResultCreate):
    reason: str = Field(..., min_length=5, max_length=1000)

