import re
import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


class EmployeeCreate(BaseModel):
    employee_number: str | None = Field(default=None, min_length=1, max_length=80)
    first_name: str = Field(min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    date_of_birth: date | None = None
    gender: str | None = Field(default=None, max_length=40)
    marital_status: str | None = Field(default=None, max_length=40)
    nationality: str | None = Field(default=None, max_length=80)
    personal_email: EmailStr | None = None
    phone_number: str | None = Field(default=None, max_length=40)
    user_id: uuid.UUID | None = None
    joining_date: date
    employment_type: str = Field(default="full_time", max_length=40)
    employment_status: str = Field(default="active", max_length=40)
    branch_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    designation_id: uuid.UUID | None = None
    reporting_manager_id: uuid.UUID | None = None
    probation_end_date: date | None = None
    confirmation_date: date | None = None
    work_location: str | None = Field(default=None, max_length=200)
    employment_category: str | None = Field(default=None, max_length=80)
    education: list[dict[str, Any]] = Field(default_factory=list, max_length=30)
    professional_experience: list[dict[str, Any]] = Field(default_factory=list, max_length=30)
    skills: list[str] = Field(default_factory=list, max_length=100)
    certifications: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    notes: str | None = Field(default=None, max_length=10000)
    custom_values: dict[str, Any] = Field(default_factory=dict)

    @field_validator("employee_number")
    @classmethod
    def normalize_number(cls, value):
        return value.strip().upper() if value else value

    @field_validator("phone_number")
    @classmethod
    def valid_phone(cls, value):
        if value and (len(re.sub(r"[\s().+-]", "", value)) < 7 or not re.fullmatch(r"[+0-9().\s-]+", value)):
            raise ValueError("Enter a valid phone number")
        return value

    @field_validator("employment_type")
    @classmethod
    def valid_employment_type(cls, value):
        if value not in {"full_time", "part_time", "contract", "intern", "temporary"}:
            raise ValueError("Unsupported employment type")
        return value

    @field_validator("employment_status")
    @classmethod
    def valid_employment_status(cls, value):
        if value not in {"active", "on_leave", "probation", "terminated"}:
            raise ValueError("Unsupported employment status")
        return value

    @model_validator(mode="after")
    def validate_dates(self):
        if self.date_of_birth and self.date_of_birth >= date.today():
            raise ValueError("Date of birth must be in the past")
        if self.probation_end_date and self.probation_end_date < self.joining_date:
            raise ValueError("Probation end date cannot be before joining date")
        if self.confirmation_date and self.confirmation_date < self.joining_date:
            raise ValueError("Confirmation date cannot be before joining date")
        return self


class EmployeeUpdate(BaseModel):
    employee_number: str | None = Field(default=None, min_length=1, max_length=80)
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    date_of_birth: date | None = None
    gender: str | None = Field(default=None, max_length=40)
    marital_status: str | None = Field(default=None, max_length=40)
    nationality: str | None = Field(default=None, max_length=80)
    personal_email: EmailStr | None = None
    phone_number: str | None = Field(default=None, max_length=40)
    user_id: uuid.UUID | None = None
    joining_date: date | None = None
    employment_type: str | None = Field(default=None, max_length=40)
    employment_status: str | None = Field(default=None, max_length=40)
    branch_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    designation_id: uuid.UUID | None = None
    reporting_manager_id: uuid.UUID | None = None
    probation_end_date: date | None = None
    confirmation_date: date | None = None
    work_location: str | None = Field(default=None, max_length=200)
    employment_category: str | None = Field(default=None, max_length=80)
    education: list[dict[str, Any]] | None = Field(default=None, max_length=30)
    professional_experience: list[dict[str, Any]] | None = Field(default=None, max_length=30)
    skills: list[str] | None = Field(default=None, max_length=100)
    certifications: list[dict[str, Any]] | None = Field(default=None, max_length=50)
    notes: str | None = Field(default=None, max_length=10000)
    custom_values: dict[str, Any] | None = None
    change_reason: str | None = Field(default=None, max_length=1000)
    effective_date: date | None = None

    @field_validator("employee_number")
    @classmethod
    def normalize_number(cls, value):
        return value.strip().upper() if value else value

    @field_validator("phone_number")
    @classmethod
    def valid_phone(cls, value):
        if value and (len(re.sub(r"[\s().+-]", "", value)) < 7 or not re.fullmatch(r"[+0-9().\s-]+", value)):
            raise ValueError("Enter a valid phone number")
        return value

    @field_validator("employment_type")
    @classmethod
    def valid_employment_type(cls, value):
        if value and value not in {"full_time", "part_time", "contract", "intern", "temporary"}:
            raise ValueError("Unsupported employment type")
        return value

    @field_validator("employment_status")
    @classmethod
    def valid_employment_status(cls, value):
        if value and value not in {"active", "on_leave", "probation", "terminated"}:
            raise ValueError("Unsupported employment status")
        return value


class EmployeeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    organization_id: uuid.UUID
    user_id: uuid.UUID | None
    employee_number: str
    first_name: str
    middle_name: str | None
    last_name: str
    date_of_birth: date | None
    gender: str | None
    marital_status: str | None
    nationality: str | None
    personal_email: str | None
    phone_number: str | None
    joining_date: date
    employment_type: str
    employment_status: str
    branch_id: uuid.UUID | None
    department_id: uuid.UUID | None
    designation_id: uuid.UUID | None
    reporting_manager_id: uuid.UUID | None
    probation_end_date: date | None
    confirmation_date: date | None
    work_location: str | None
    employment_category: str | None
    education: list
    professional_experience: list
    skills: list
    certifications: list
    notes: str | None
    custom_values: dict
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AddressCreate(BaseModel):
    address_type: str = Field(pattern="^(current|permanent)$")
    line1: str = Field(min_length=1, max_length=250)
    line2: str | None = Field(default=None, max_length=250)
    city: str = Field(min_length=1, max_length=120)
    state: str | None = Field(default=None, max_length=120)
    postal_code: str | None = Field(default=None, max_length=30)
    country: str = Field(min_length=1, max_length=120)


class EmergencyContactCreate(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)
    relationship: str = Field(min_length=1, max_length=80)
    phone_number: str = Field(min_length=3, max_length=40)
    email: EmailStr | None = None
    is_primary: bool = False


class HistoryCreate(BaseModel):
    change_type: str = Field(min_length=2, max_length=80)
    previous_value: dict = Field(default_factory=dict)
    new_value: dict = Field(default_factory=dict)
    effective_date: date
    reason: str | None = Field(default=None, max_length=1000)


class CustomFieldCreate(BaseModel):
    key: str = Field(pattern="^[a-z][a-z0-9_]{1,79}$")
    label: str = Field(min_length=1, max_length=120)
    data_type: str = Field(pattern="^(text|number|date|boolean|select)$")
    required: bool = False
    options: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_options(self):
        if self.data_type == "select" and not self.options:
            raise ValueError("Select fields require at least one option")
        return self


class EmployeeBulkIds(BaseModel):
    employee_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
