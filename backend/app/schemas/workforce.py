import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class AttendancePolicyCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    branch_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    employee_id: uuid.UUID | None = None
    timezone_name: str = Field(min_length=1, max_length=80)
    start_time: time
    end_time: time
    working_days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4], min_length=1, max_length=7)
    grace_minutes: int = Field(default=0, ge=0, le=240)
    late_threshold_minutes: int = Field(default=0, ge=0, le=720)
    early_threshold_minutes: int = Field(default=0, ge=0, le=720)
    minimum_minutes: int = Field(default=240, ge=0, le=1440)
    half_day_minutes: int = Field(default=240, ge=0, le=1440)
    full_day_minutes: int = Field(default=480, ge=1, le=1440)
    break_minutes: int = Field(default=60, ge=0, le=720)
    cutoff_local_time: time = time(4, 0)
    effective_from: date
    effective_until: date | None = None

    @model_validator(mode="after")
    def validate_policy(self):
        if len(set(self.working_days)) != len(self.working_days) or any(day not in range(7) for day in self.working_days):
            raise ValueError("Working days must be unique weekdays from 0 to 6")
        if self.full_day_minutes < self.half_day_minutes:
            raise ValueError("Full-day minutes must be at least the half-day threshold")
        if self.effective_until and self.effective_until < self.effective_from:
            raise ValueError("Policy end date cannot precede its effective date")
        return self


class ShiftCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    code: str = Field(min_length=1, max_length=40)
    start_time: time
    end_time: time
    break_minutes: int = Field(default=0, ge=0, le=720)
    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4], min_length=1, max_length=7)
    grace_minutes: int = Field(default=0, ge=0, le=240)
    timezone_name: str = Field(min_length=1, max_length=80)
    overnight: bool = False

    @model_validator(mode="after")
    def valid_weekdays_and_overnight(self):
        if len(set(self.weekdays)) != len(self.weekdays) or any(day not in range(7) for day in self.weekdays):
            raise ValueError("Weekdays must be unique values from 0 to 6")
        if self.end_time <= self.start_time and not self.overnight:
            raise ValueError("An end time before or equal to start time requires an overnight shift")
        return self


class ShiftAssignmentCreate(BaseModel):
    shift_id: uuid.UUID
    employee_id: uuid.UUID | None = None
    branch_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    effective_from: date
    effective_until: date | None = None
    rotation: list[uuid.UUID] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def valid_scope(self):
        if sum(value is not None for value in (self.employee_id, self.branch_id, self.department_id)) != 1:
            raise ValueError("Specify exactly one employee, branch, or department assignment")
        if self.effective_until and self.effective_until < self.effective_from:
            raise ValueError("Assignment end date cannot precede its start date")
        return self


class WeeklyOffCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    branch_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    employee_id: uuid.UUID | None = None
    weekdays: list[int] = Field(min_length=1, max_length=7)
    effective_from: date
    effective_until: date | None = None


class HolidayCalendarCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    branch_id: uuid.UUID | None = None
    timezone_name: str = Field(min_length=1, max_length=80)


class HolidayCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    holiday_date: date
    description: str | None = Field(default=None, max_length=1000)
    optional: bool = False
    recurrence: Literal["none", "yearly"] = "none"


class CorrectionCreate(BaseModel):
    correction_type: Literal["missing_check_in", "missing_check_out", "incorrect_time", "missing_record"]
    work_date: date
    proposed_check_in: datetime | None = None
    proposed_check_out: datetime | None = None
    reason: str = Field(min_length=5, max_length=1000)

    @model_validator(mode="after")
    def require_timezone_and_time(self):
        for value in (self.proposed_check_in, self.proposed_check_out):
            if value and value.tzinfo is None:
                raise ValueError("Proposed attendance times must include a timezone")
        if self.correction_type in {"missing_check_in", "incorrect_time", "missing_record"} and not self.proposed_check_in:
            raise ValueError("A proposed check-in time is required")
        if self.correction_type in {"missing_check_out", "incorrect_time", "missing_record"} and not self.proposed_check_out:
            raise ValueError("A proposed check-out time is required")
        return self


class DecisionInput(BaseModel):
    action: Literal["approve", "reject"]
    reason: str | None = Field(default=None, max_length=1000)


class LeaveTypeCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    code: str = Field(min_length=1, max_length=40)
    paid: bool = True


class LeavePolicyCreate(BaseModel):
    leave_type_id: uuid.UUID
    name: str = Field(min_length=2, max_length=120)
    annual_entitlement: Decimal = Field(ge=0, le=366, max_digits=8, decimal_places=2)
    accrual_frequency: Literal["none", "monthly", "annual"] = "annual"
    maximum_balance: Decimal | None = Field(default=None, ge=0, max_digits=8, decimal_places=2)
    carry_forward_limit: Decimal = Field(default=Decimal("0"), ge=0, max_digits=8, decimal_places=2)
    expiry_months: int | None = Field(default=None, ge=1, le=120)
    minimum_notice_days: int = Field(default=0, ge=0, le=365)
    maximum_consecutive_days: int | None = Field(default=None, ge=1, le=366)
    allow_half_day: bool = False
    attachment_required_after_days: int | None = Field(default=None, ge=1, le=366)
    probation_eligible: bool = False
    allow_overdraft: bool = False
    approval_mode: Literal["hr", "manager", "manager_then_hr"] = "hr"
    working_days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4], min_length=1, max_length=7)
    effective_from: date
    effective_until: date | None = None

    @model_validator(mode="after")
    def valid_policy_dates(self):
        if self.effective_until and self.effective_until < self.effective_from:
            raise ValueError("Policy end date cannot precede its start date")
        if len(set(self.working_days)) != len(self.working_days) or any(day not in range(7) for day in self.working_days):
            raise ValueError("Working days must be unique weekdays from 0 to 6")
        return self


class LeavePolicyAssignmentCreate(BaseModel):
    policy_id: uuid.UUID
    employee_id: uuid.UUID | None = None
    branch_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    effective_from: date
    effective_until: date | None = None

    @model_validator(mode="after")
    def valid_scope(self):
        if sum(value is not None for value in (self.employee_id, self.branch_id, self.department_id)) != 1:
            raise ValueError("Specify exactly one employee, branch, or department assignment")
        return self


class LeaveRequestCreate(BaseModel):
    leave_type_id: uuid.UUID
    start_date: date
    end_date: date
    start_half: Literal["morning", "afternoon"] | None = None
    end_half: Literal["morning", "afternoon"] | None = None
    reason: str = Field(min_length=5, max_length=2000)


class LeaveBalanceAdjustment(BaseModel):
    employee_id: uuid.UUID
    leave_type_id: uuid.UUID
    leave_year: int = Field(ge=2000, le=2200)
    amount: Decimal = Field(ge=-366, le=366, max_digits=8, decimal_places=2)
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("amount")
    @classmethod
    def nonzero_adjustment(cls, value: Decimal) -> Decimal:
        if value == 0:
            raise ValueError("Balance adjustment cannot be zero")
        return value


class OvertimePolicyCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    minimum_minutes: int = Field(default=30, ge=1, le=1440)
    maximum_minutes_per_day: int = Field(default=240, ge=1, le=1440)
    approval_mode: Literal["hr", "manager", "manager_then_hr"] = "manager_then_hr"
    effective_from: date
    effective_until: date | None = None


class OvertimeRequestCreate(BaseModel):
    work_date: date
    start_at: datetime
    end_at: datetime
    reason: str = Field(min_length=5, max_length=1000)

    @model_validator(mode="after")
    def validate_window(self):
        if self.start_at.tzinfo is None or self.end_at.tzinfo is None:
            raise ValueError("Overtime timestamps must include a timezone")
        if self.end_at <= self.start_at:
            raise ValueError("Overtime end must be after the start")
        return self


class ModelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
