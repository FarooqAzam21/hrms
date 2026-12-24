import uuid
from datetime import date, datetime, time
from decimal import Decimal
from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String, Text, Time, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship as orm_relationship
from app.models.base import Base, Timestamped, UUIDPrimaryKey

class Organization(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "organizations"
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    legal_name: Mapped[str | None] = mapped_column(String(250))
    country_code: Mapped[str | None] = mapped_column(String(2))
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class User(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    is_super_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

class TenantEntity(UUIDPrimaryKey, Timestamped, Base):
    __abstract__ = True
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)

class OrganizationSetting(TenantEntity, Base):
    __tablename__ = "organization_settings"
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "key"),)

class Branch(TenantEntity, Base):
    __tablename__ = "branches"
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    address: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "code"),)

class Department(TenantEntity, Base):
    __tablename__ = "departments"
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("branches.id"), index=True)
    __table_args__ = (UniqueConstraint("organization_id", "code"),)

class Designation(TenantEntity, Base):
    __tablename__ = "designations"
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "code"),)

class Membership(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "organization_memberships"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "user_id"),)

class Role(TenantEntity, Base):
    __tablename__ = "roles"
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "name"),)

class Permission(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "permissions"
    key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(String(250), nullable=False)

class RolePermission(UUIDPrimaryKey, Base):
    __tablename__ = "role_permissions"
    role_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("roles.id", ondelete="CASCADE"), nullable=False, index=True)
    permission_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("permissions.id", ondelete="CASCADE"), nullable=False, index=True)
    __table_args__ = (UniqueConstraint("role_id", "permission_id"),)

class UserRole(UUIDPrimaryKey, Base):
    __tablename__ = "user_roles"
    membership_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organization_memberships.id", ondelete="CASCADE"), nullable=False, index=True)
    role_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("roles.id", ondelete="CASCADE"), nullable=False, index=True)
    __table_args__ = (UniqueConstraint("membership_id", "role_id"),)

class RefreshToken(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "refresh_tokens"
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class AuditLog(UUIDPrimaryKey, Base):
    __tablename__ = "audit_logs"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(120), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(100), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(100))
    details: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

class Employee(TenantEntity, Base):
    __tablename__ = "employees"
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"), index=True)
    employee_number: Mapped[str] = mapped_column(String(80), nullable=False)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    middle_name: Mapped[str | None] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    gender: Mapped[str | None] = mapped_column(String(40))
    marital_status: Mapped[str | None] = mapped_column(String(40))
    nationality: Mapped[str | None] = mapped_column(String(80))
    profile_photo_key: Mapped[str | None] = mapped_column(String(500))
    personal_email: Mapped[str | None] = mapped_column(String(320))
    phone_number: Mapped[str | None] = mapped_column(String(40))
    joining_date: Mapped[date] = mapped_column(Date, nullable=False)
    employment_type: Mapped[str] = mapped_column(String(40), nullable=False, default="full_time")
    employment_status: Mapped[str] = mapped_column(String(40), nullable=False, default="active", index=True)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("branches.id", ondelete="RESTRICT"), index=True)
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="RESTRICT"), index=True)
    designation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("designations.id", ondelete="RESTRICT"), index=True)
    reporting_manager_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"), index=True)
    probation_end_date: Mapped[date | None] = mapped_column(Date)
    confirmation_date: Mapped[date | None] = mapped_column(Date)
    work_location: Mapped[str | None] = mapped_column(String(200))
    employment_category: Mapped[str | None] = mapped_column(String(80))
    education: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    professional_experience: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    skills: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    certifications: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    custom_values: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    organization: Mapped["Organization"] = orm_relationship()
    linked_user: Mapped["User | None"] = orm_relationship(foreign_keys=[user_id])
    branch: Mapped["Branch | None"] = orm_relationship(foreign_keys=[branch_id])
    department: Mapped["Department | None"] = orm_relationship(foreign_keys=[department_id])
    designation: Mapped["Designation | None"] = orm_relationship(foreign_keys=[designation_id])
    reporting_manager: Mapped["Employee | None"] = orm_relationship(
        remote_side="Employee.id", foreign_keys=[reporting_manager_id], back_populates="direct_reports")
    direct_reports: Mapped[list["Employee"]] = orm_relationship(
        foreign_keys=[reporting_manager_id], back_populates="reporting_manager")
    addresses: Mapped[list["EmployeeAddress"]] = orm_relationship(back_populates="employee", cascade="all, delete-orphan")
    emergency_contacts: Mapped[list["EmployeeEmergencyContact"]] = orm_relationship(back_populates="employee", cascade="all, delete-orphan")
    documents: Mapped[list["EmployeeDocument"]] = orm_relationship(back_populates="employee", cascade="all, delete-orphan")
    history: Mapped[list["EmployeeEmploymentHistory"]] = orm_relationship(back_populates="employee", cascade="all, delete-orphan")
    __table_args__ = (
        UniqueConstraint("organization_id", "employee_number", name="uq_employee_org_number"),
        Index("ix_employee_org_name", "organization_id", "last_name", "first_name"),
        Index("ix_employee_org_joining_date", "organization_id", "joining_date"),
        Index("ix_employee_org_type_status", "organization_id", "employment_type", "employment_status"),
    )

class EmployeeAddress(TenantEntity, Base):
    __tablename__ = "employee_addresses"
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    address_type: Mapped[str] = mapped_column(String(30), nullable=False)
    line1: Mapped[str] = mapped_column(String(250), nullable=False)
    line2: Mapped[str | None] = mapped_column(String(250))
    city: Mapped[str] = mapped_column(String(120), nullable=False)
    state: Mapped[str | None] = mapped_column(String(120))
    postal_code: Mapped[str | None] = mapped_column(String(30))
    country: Mapped[str] = mapped_column(String(120), nullable=False)
    employee: Mapped["Employee"] = orm_relationship(back_populates="addresses")
    __table_args__ = (UniqueConstraint("employee_id", "address_type", name="uq_employee_address_type"),)

class EmployeeEmergencyContact(TenantEntity, Base):
    __tablename__ = "employee_emergency_contacts"
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    relationship: Mapped[str] = mapped_column(String(80), nullable=False)
    phone_number: Mapped[str] = mapped_column(String(40), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    employee: Mapped["Employee"] = orm_relationship(back_populates="emergency_contacts")

class EmployeeDocument(TenantEntity, Base):
    __tablename__ = "employee_documents"
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_on: Mapped[date | None] = mapped_column(Date)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(String(1000))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    employee: Mapped["Employee"] = orm_relationship(back_populates="documents")

class EmployeeEmploymentHistory(TenantEntity, Base):
    __tablename__ = "employee_employment_history"
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    change_type: Mapped[str] = mapped_column(String(80), nullable=False)
    previous_value: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    new_value: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str | None] = mapped_column(String(1000))
    changed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    employee: Mapped["Employee"] = orm_relationship(back_populates="history")

class EmployeeCustomField(TenantEntity, Base):
    __tablename__ = "employee_custom_fields"
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    data_type: Mapped[str] = mapped_column(String(20), nullable=False)
    required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    options: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "key", name="uq_employee_custom_field_key"),)

class EmployeeImportJob(TenantEntity, Timestamped, Base):
    __tablename__ = "employee_import_jobs"
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="validated", index=True)
    total_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    imported_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    row_results: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

class AttendancePolicy(TenantEntity, Timestamped, Base):
    __tablename__ = "attendance_policies"
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("branches.id", ondelete="CASCADE"), index=True)
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    timezone_name: Mapped[str] = mapped_column(String(80), nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    working_days: Mapped[list] = mapped_column(JSON, default=lambda: [0, 1, 2, 3, 4], nullable=False)
    grace_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    late_threshold_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    early_threshold_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    minimum_minutes: Mapped[int] = mapped_column(Integer, default=240, nullable=False)
    half_day_minutes: Mapped[int] = mapped_column(Integer, default=240, nullable=False)
    full_day_minutes: Mapped[int] = mapped_column(Integer, default=480, nullable=False)
    break_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    cutoff_local_time: Mapped[time] = mapped_column(Time, default=time(4, 0), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

class AttendanceSource(TenantEntity, Timestamped, Base):
    __tablename__ = "attendance_sources"
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_attendance_source_name"),)

class AttendanceDevice(TenantEntity, Timestamped, Base):
    __tablename__ = "attendance_devices"
    branch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("branches.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    device_type: Mapped[str] = mapped_column(String(40), nullable=False)
    credential_hash: Mapped[str | None] = mapped_column(String(128), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

class Shift(TenantEntity, Timestamped, Base):
    __tablename__ = "shifts"
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    break_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    weekdays: Mapped[list] = mapped_column(JSON, default=lambda: [0, 1, 2, 3, 4], nullable=False)
    grace_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    timezone_name: Mapped[str] = mapped_column(String(80), nullable=False)
    overnight: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_shift_org_code"),)

class ShiftAssignment(TenantEntity, Timestamped, Base):
    __tablename__ = "shift_assignments"
    shift_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("shifts.id", ondelete="CASCADE"), nullable=False, index=True)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("branches.id", ondelete="CASCADE"), index=True)
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="CASCADE"), index=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)
    rotation: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    __table_args__ = (Index("ix_shift_assignment_employee_dates", "organization_id", "employee_id", "effective_from", "effective_until"),)

class ShiftSchedule(TenantEntity, Timestamped, Base):
    __tablename__ = "shift_schedules"
    assignment_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("shift_assignments.id", ondelete="CASCADE"), nullable=False, index=True)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    shift_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("shifts.id", ondelete="CASCADE"), nullable=False)
    __table_args__ = (UniqueConstraint("assignment_id", "effective_date", name="uq_shift_schedule_assignment_date"),)

class WeeklyOffPolicy(TenantEntity, Timestamped, Base):
    __tablename__ = "weekly_off_policies"
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("branches.id", ondelete="CASCADE"))
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    weekdays: Mapped[list] = mapped_column(JSON, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)

class HolidayCalendar(TenantEntity, Timestamped, Base):
    __tablename__ = "holiday_calendars"
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("branches.id", ondelete="CASCADE"))
    timezone_name: Mapped[str] = mapped_column(String(80), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

class Holiday(TenantEntity, Timestamped, Base):
    __tablename__ = "holidays"
    calendar_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("holiday_calendars.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    holiday_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(String(1000))
    optional: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    recurrence: Mapped[str] = mapped_column(String(20), default="none", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

class AttendanceRecord(TenantEntity, Timestamped, Base):
    __tablename__ = "attendance_records"
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    shift_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("shifts.id", ondelete="SET NULL"))
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    timezone_name: Mapped[str] = mapped_column(String(80), nullable=False)
    first_check_in: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_check_out: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worked_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    break_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    late_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    early_departure_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="present", nullable=False, index=True)
    is_missing_checkout: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source: Mapped[str] = mapped_column(String(30), default="web", nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "employee_id", "work_date", name="uq_attendance_org_employee_day"),
                      Index("ix_attendance_org_date_status", "organization_id", "work_date", "status"))

class AttendanceEvent(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "attendance_events"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    attendance_record_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("attendance_records.id", ondelete="CASCADE"), nullable=False, index=True)
    shift_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("shifts.id", ondelete="SET NULL"))
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    device_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("attendance_devices.id", ondelete="SET NULL"))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    correction_request_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("attendance_correction_requests.id", use_alter=True, ondelete="SET NULL"))
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    __table_args__ = (Index("ix_attendance_event_employee_time", "organization_id", "employee_id", "occurred_at"),)

class AttendanceCorrectionRequest(TenantEntity, Timestamped, Base):
    __tablename__ = "attendance_correction_requests"
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    attendance_record_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("attendance_records.id", ondelete="SET NULL"))
    correction_type: Mapped[str] = mapped_column(String(40), nullable=False)
    proposed_check_in: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    proposed_check_out: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)
    requested_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)

class AttendanceCorrectionApproval(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "attendance_correction_approvals"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    request_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("attendance_correction_requests.id", ondelete="CASCADE"), nullable=False, index=True)
    approver_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(1000))

class LeaveType(TenantEntity, Timestamped, Base):
    __tablename__ = "leave_types"
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    paid: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_leave_type_org_code"),)

class LeavePolicy(TenantEntity, Timestamped, Base):
    __tablename__ = "leave_policies"
    leave_type_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leave_types.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    annual_entitlement: Mapped[Decimal] = mapped_column(Numeric(8, 2), nullable=False)
    accrual_frequency: Mapped[str] = mapped_column(String(20), default="annual", nullable=False)
    maximum_balance: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    carry_forward_limit: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=0, nullable=False)
    expiry_months: Mapped[int | None] = mapped_column(Integer)
    minimum_notice_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    maximum_consecutive_days: Mapped[int | None] = mapped_column(Integer)
    allow_half_day: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    attachment_required_after_days: Mapped[int | None] = mapped_column(Integer)
    probation_eligible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allow_overdraft: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approval_mode: Mapped[str] = mapped_column(String(30), default="hr", nullable=False)
    working_days: Mapped[list] = mapped_column(JSON, default=lambda: [0, 1, 2, 3, 4], nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

class LeavePolicyAssignment(TenantEntity, Timestamped, Base):
    __tablename__ = "leave_policy_assignments"
    policy_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leave_policies.id", ondelete="CASCADE"), nullable=False, index=True)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("branches.id", ondelete="CASCADE"), index=True)
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="CASCADE"), index=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)

class EmployeeLeaveBalance(TenantEntity, Timestamped, Base):
    __tablename__ = "employee_leave_balances"
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    leave_type_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leave_types.id", ondelete="CASCADE"), nullable=False, index=True)
    leave_year: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_cache: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=0, nullable=False)
    __table_args__ = (UniqueConstraint("organization_id", "employee_id", "leave_type_id", "leave_year", name="uq_leave_balance_year"),)

class LeaveRequest(TenantEntity, Timestamped, Base):
    __tablename__ = "leave_requests"
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    leave_type_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leave_types.id", ondelete="RESTRICT"), nullable=False, index=True)
    policy_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("leave_policies.id", ondelete="SET NULL"))
    start_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    end_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    start_half: Mapped[str | None] = mapped_column(String(10))
    end_half: Mapped[str | None] = mapped_column(String(10))
    requested_days: Mapped[Decimal] = mapped_column(Numeric(8, 2), nullable=False)
    reason: Mapped[str] = mapped_column(String(2000), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)
    attachment_key: Mapped[str | None] = mapped_column(String(500))

class LeaveApproval(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "leave_approvals"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    request_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leave_requests.id", ondelete="CASCADE"), nullable=False, index=True)
    approval_level: Mapped[int] = mapped_column(Integer, nullable=False)
    approver_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    comments: Mapped[str | None] = mapped_column(String(1000))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class LeaveLedgerEntry(UUIDPrimaryKey, Base):
    __tablename__ = "leave_ledger_entries"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    leave_type_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leave_types.id", ondelete="RESTRICT"), nullable=False, index=True)
    request_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("leave_requests.id", ondelete="SET NULL"))
    entry_type: Mapped[str] = mapped_column(String(30), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    balance_after: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(180), unique=True, nullable=False)
    reason: Mapped[str | None] = mapped_column(String(1000))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

class WorkforceTaskRun(UUIDPrimaryKey, Base):
    __tablename__ = "workforce_task_runs"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    task_name: Mapped[str] = mapped_column(String(80), nullable=False)
    period_key: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")
    processed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary: Mapped[str | None] = mapped_column(String(2000))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("organization_id", "task_name", "period_key", name="uq_workforce_task_org_period"),)

class OvertimePolicy(TenantEntity, Timestamped, Base):
    __tablename__ = "overtime_policies"
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    minimum_minutes: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    maximum_minutes_per_day: Mapped[int] = mapped_column(Integer, default=240, nullable=False)
    approval_mode: Mapped[str] = mapped_column(String(30), default="manager_then_hr", nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

class OvertimeRecord(TenantEntity, Timestamped, Base):
    __tablename__ = "overtime_records"
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    policy_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("overtime_policies.id", ondelete="SET NULL"))
    work_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)

class OvertimeApproval(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "overtime_approvals"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    overtime_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("overtime_records.id", ondelete="CASCADE"), nullable=False, index=True)
    approval_level: Mapped[int] = mapped_column(Integer, nullable=False)
    approver_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    comments: Mapped[str | None] = mapped_column(String(1000))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
