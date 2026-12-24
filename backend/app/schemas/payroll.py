from datetime import date
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class CompanyCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    code: str = Field(min_length=2, max_length=50)
    legal_name: str | None = Field(default=None, max_length=250)
    tax_registration_number: str | None = Field(default=None, max_length=100)


class CalendarCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    code: str = Field(min_length=2, max_length=50)
    period_type: str = "monthly"
    proration_basis: str = "calendar_days"
    rounding_mode: str = "half_up"


class PeriodCreate(BaseModel):
    calendar_id: UUID
    name: str = Field(min_length=2, max_length=120)
    period_start: date
    period_end: date
    pay_date: date

    @model_validator(mode="after")
    def valid_window(self):
        if self.period_end < self.period_start or not self.period_start <= self.pay_date <= self.period_end:
            raise ValueError("Period end and pay date must fall within the period")
        return self


class ComponentCreate(BaseModel):
    code: str = Field(min_length=2, max_length=60)
    name: str = Field(min_length=2, max_length=140)
    component_type: str
    calculation_type: str
    taxable: bool = True
    included_in_gross: bool = True
    statutory_wage: bool = True
    show_on_payslip: bool = True
    effective_from: date
    effective_until: date | None = None


class StructureLineInput(BaseModel):
    component_id: UUID
    amount: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=14, decimal_places=2)
    rate: Decimal = Field(default=Decimal("0"), ge=0, le=10000, max_digits=9, decimal_places=6)
    formula: str | None = Field(default=None, max_length=1000)


class StructureCreate(BaseModel):
    code: str = Field(min_length=2, max_length=60)
    name: str = Field(min_length=2, max_length=140)
    description: str | None = Field(default=None, max_length=1000)
    effective_from: date
    effective_until: date | None = None
    lines: list[StructureLineInput] = Field(default_factory=list)


class SalaryAssignmentCreate(BaseModel):
    employee_id: UUID
    company_id: UUID
    branch_id: UUID | None = None
    structure_id: UUID
    province: str = Field(min_length=2, max_length=40)
    basic_salary: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    effective_from: date
    reason: str = Field(min_length=5, max_length=1000)
    lines: list[StructureLineInput] = Field(default_factory=list)


class TaxSlabInput(BaseModel):
    lower_bound: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    upper_bound: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    base_tax: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    marginal_rate: Decimal = Field(ge=0, le=1, max_digits=9, decimal_places=6)


class TaxConfigCreate(BaseModel):
    tax_year: int = Field(ge=2000, le=2200)
    effective_from: date
    effective_until: date
    surcharge_threshold: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    surcharge_rate: Decimal = Field(default=Decimal("0"), ge=0, le=1, max_digits=9, decimal_places=6)
    source_url: str = Field(min_length=8, max_length=1000)
    source_reference: str = Field(min_length=4, max_length=250)
    verification_status: str = "verified"
    slabs: list[TaxSlabInput] = Field(min_length=1)

    @model_validator(mode="after")
    def valid_slabs(self):
        ordered = sorted(self.slabs, key=lambda x: x.lower_bound)
        if not ordered or ordered[0].lower_bound != 0:
            raise ValueError("Tax slabs must start at zero")
        for i, slab in enumerate(ordered):
            if slab.upper_bound is not None and slab.upper_bound <= slab.lower_bound:
                raise ValueError("A tax slab upper bound must exceed its lower bound")
            if i < len(ordered) - 1 and slab.upper_bound != ordered[i + 1].lower_bound:
                raise ValueError("Tax slabs must be contiguous")
        if ordered[-1].upper_bound is not None:
            raise ValueError("The final tax slab must have no upper bound")
        self.slabs = ordered
        return self


class StatutoryRuleCreate(BaseModel):
    scheme: str = Field(min_length=2, max_length=40)
    jurisdiction: str = Field(default="federal", max_length=40)
    province: str | None = Field(default=None, max_length=40)
    employee_class: str = Field(default="all", max_length=80)
    calculation_basis: str = "statutory_wage"
    employer_rate: Decimal = Field(default=Decimal("0"), ge=0, le=1, max_digits=9, decimal_places=6)
    employee_rate: Decimal = Field(default=Decimal("0"), ge=0, le=1, max_digits=9, decimal_places=6)
    wage_floor: Decimal = Field(default=Decimal("0"), ge=0, max_digits=14, decimal_places=2)
    wage_ceiling: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    eligibility: dict = Field(default_factory=dict)
    effective_from: date
    effective_until: date | None = None
    source_url: str = Field(min_length=8, max_length=1000)
    source_reference: str = Field(min_length=4, max_length=250)
    verification_status: str = "awaiting_legal_verification"

    @model_validator(mode="after")
    def valid_jurisdiction(self):
        provinces = {"Sindh", "Punjab", "Khyber Pakhtunkhwa", "Balochistan"}
        if self.calculation_basis not in {"statutory_wage", "basic_salary", "gross_earnings"}:
            raise ValueError("Unsupported statutory contribution basis")
        if self.scheme.upper() == "EOBI":
            if self.jurisdiction != "federal" or self.province is not None:
                raise ValueError("EOBI rules must use federal jurisdiction without a province")
        else:
            province_jurisdiction = {
                "Sindh": "sindh", "Punjab": "punjab",
                "Khyber Pakhtunkhwa": "khyber_pakhtunkhwa", "Balochistan": "balochistan",
            }
            if self.province not in provinces:
                raise ValueError("Provincial scheme must specify its province")
            expected = province_jurisdiction[self.province]
            if self.jurisdiction == "federal":
                self.jurisdiction = expected
            elif self.jurisdiction != expected:
                raise ValueError("Province and statutory jurisdiction do not match")
        return self


class MinimumWageCreate(BaseModel):
    province: str = Field(min_length=2, max_length=40)
    employee_class: str = Field(default="all", max_length=80)
    wage_basis: str = "monthly"
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    assumed_workdays: int | None = Field(default=None, ge=1, le=31)
    effective_from: date
    effective_until: date | None = None
    source_url: str = Field(min_length=8, max_length=1000)
    source_reference: str = Field(min_length=4, max_length=250)
    verification_status: str = "awaiting_legal_verification"


class RunPreviewRequest(BaseModel):
    period_id: UUID
    employee_ids: list[UUID] | None = None
    excluded_employee_ids: list[UUID] = Field(default_factory=list)


class LoanCreate(BaseModel):
    employee_id: UUID
    loan_type: str = "loan"
    principal: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    installment_amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    starts_on: date
    reason: str = Field(min_length=5, max_length=1000)


class LoanAdjustmentCreate(BaseModel):
    action: str
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    idempotency_key: str = Field(min_length=8, max_length=180)
    reason: str = Field(min_length=5, max_length=1000)

    @model_validator(mode="after")
    def valid_action(self):
        if self.action not in {"manual_repayment", "adjustment_increase", "adjustment_decrease"}:
            raise ValueError("Unsupported loan adjustment action")
        return self


class ReimbursementCreate(BaseModel):
    employee_id: UUID
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    description: str = Field(min_length=3, max_length=1000)
    incurred_on: date


class PayrollVariableCreate(BaseModel):
    period_id: UUID
    employee_id: UUID
    component_id: UUID
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    reason: str = Field(min_length=5, max_length=1000)


class TaxAdjustmentCreate(BaseModel):
    employee_id: UUID
    tax_year: int = Field(ge=2000, le=2200)
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    adjustment_type: str
    reason: str = Field(min_length=5, max_length=1000)
    effective_on: date


class DecisionInput(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)


class ComplianceOverrideInput(BaseModel):
    reason: str = Field(min_length=10, max_length=1000)


class PaymentMark(BaseModel):
    payment_reference: str = Field(min_length=3, max_length=200)
    reason: str = Field(min_length=5, max_length=1000)


class CorrectionCreate(BaseModel):
    employee_id: UUID | None = None
    amount: Decimal = Field(max_digits=14, decimal_places=2)
    correction_type: str
    reason: str = Field(min_length=5, max_length=1000)

