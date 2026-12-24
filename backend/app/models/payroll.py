import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamped, UUIDPrimaryKey


class PayrollTenant(UUIDPrimaryKey, Timestamped, Base):
    __abstract__ = True
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)


class PayrollCompany(PayrollTenant, Base):
    __tablename__ = "payroll_companies"
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    legal_name: Mapped[str | None] = mapped_column(String(250))
    tax_registration_number: Mapped[str | None] = mapped_column(String(100))
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="PKR")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_payroll_company_code"),)


class PayrollCalendar(PayrollTenant, Base):
    __tablename__ = "payroll_calendars"
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    period_type: Mapped[str] = mapped_column(String(20), nullable=False, default="monthly")
    proration_basis: Mapped[str] = mapped_column(String(20), nullable=False, default="calendar_days")
    rounding_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="half_up")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_payroll_calendar_code"),)


class PayrollPeriod(PayrollTenant, Base):
    __tablename__ = "payroll_periods"
    calendar_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_calendars.id", ondelete="RESTRICT"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    pay_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")
    __table_args__ = (UniqueConstraint("organization_id", "calendar_id", "period_start", "period_end", name="uq_payroll_period_window"),)


class PayComponent(PayrollTenant, Base):
    __tablename__ = "pay_components"
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(140), nullable=False)
    component_type: Mapped[str] = mapped_column(String(30), nullable=False)  # earning, deduction, employer_contribution
    calculation_type: Mapped[str] = mapped_column(String(20), nullable=False)  # fixed, percentage, formula
    taxable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    included_in_gross: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    statutory_wage: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    show_on_payslip: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    __table_args__ = (UniqueConstraint("organization_id", "code", "effective_from", name="uq_pay_component_revision"),)


class PayStructure(PayrollTenant, Base):
    __tablename__ = "pay_structures"
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(140), nullable=False)
    description: Mapped[str | None] = mapped_column(String(1000))
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    __table_args__ = (UniqueConstraint("organization_id", "code", "effective_from", name="uq_pay_structure_revision"),)


class PayStructureLine(UUIDPrimaryKey, Base):
    __tablename__ = "pay_structure_lines"
    structure_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("pay_structures.id", ondelete="CASCADE"), nullable=False, index=True)
    component_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("pay_components.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    rate: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False, default=0)
    formula: Mapped[str | None] = mapped_column(String(1000))
    __table_args__ = (UniqueConstraint("structure_id", "component_id", name="uq_structure_component"),)


class SalaryAssignment(PayrollTenant, Base):
    __tablename__ = "salary_assignments"
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_companies.id", ondelete="RESTRICT"), nullable=False, index=True)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("branches.id", ondelete="RESTRICT"), index=True)
    structure_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("pay_structures.id", ondelete="RESTRICT"), nullable=False)
    province: Mapped[str] = mapped_column(String(40), nullable=False)
    basic_salary: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (Index("ix_salary_assignment_effective", "organization_id", "employee_id", "effective_from", "effective_until"),)


class SalaryAssignmentLine(UUIDPrimaryKey, Base):
    __tablename__ = "salary_assignment_lines"
    assignment_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("salary_assignments.id", ondelete="CASCADE"), nullable=False, index=True)
    component_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("pay_components.id", ondelete="RESTRICT"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    rate: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False, default=0)
    formula: Mapped[str | None] = mapped_column(String(1000))
    __table_args__ = (UniqueConstraint("assignment_id", "component_id", name="uq_salary_assignment_component"),)


class TaxConfiguration(PayrollTenant, Base):
    __tablename__ = "payroll_tax_configurations"
    tax_year: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date] = mapped_column(Date, nullable=False)
    surcharge_threshold: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    surcharge_rate: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False, default=0)
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(250), nullable=False)
    verification_status: Mapped[str] = mapped_column(String(30), nullable=False, default="awaiting_legal_verification")
    configured_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (UniqueConstraint("organization_id", "tax_year", name="uq_payroll_tax_year"),)


class TaxSlab(UUIDPrimaryKey, Base):
    __tablename__ = "payroll_tax_slabs"
    configuration_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_tax_configurations.id", ondelete="CASCADE"), nullable=False, index=True)
    lower_bound: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    upper_bound: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    base_tax: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    marginal_rate: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (UniqueConstraint("configuration_id", "position", name="uq_tax_slab_position"),)


class EmployeeTaxAdjustment(PayrollTenant, Timestamped, Base):
    __tablename__ = "payroll_tax_adjustments"
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    tax_year: Mapped[int] = mapped_column(Integer, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    adjustment_type: Mapped[str] = mapped_column(String(30), nullable=False)  # prior_tax_paid, tax_credit, extra_withholding
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    effective_on: Mapped[date] = mapped_column(Date, nullable=False)
    approved_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)


class StatutoryRule(PayrollTenant, Base):
    __tablename__ = "payroll_statutory_rules"
    scheme: Mapped[str] = mapped_column(String(40), nullable=False)
    jurisdiction: Mapped[str] = mapped_column(String(40), nullable=False, default="federal")
    province: Mapped[str | None] = mapped_column(String(40))
    employee_class: Mapped[str] = mapped_column(String(80), nullable=False, default="all")
    calculation_basis: Mapped[str] = mapped_column(String(40), nullable=False, default="statutory_wage")
    employer_rate: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False, default=0)
    employee_rate: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False, default=0)
    wage_floor: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    wage_ceiling: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    eligibility: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(250), nullable=False)
    verification_status: Mapped[str] = mapped_column(String(30), nullable=False, default="awaiting_legal_verification")
    __table_args__ = (Index("ix_payroll_statutory_effective", "organization_id", "scheme", "province", "effective_from", "effective_until"),)


class MinimumWageRule(PayrollTenant, Base):
    __tablename__ = "payroll_minimum_wage_rules"
    province: Mapped[str] = mapped_column(String(40), nullable=False)
    employee_class: Mapped[str] = mapped_column(String(80), nullable=False, default="all")
    wage_basis: Mapped[str] = mapped_column(String(20), nullable=False, default="monthly")
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    assumed_workdays: Mapped[int | None] = mapped_column(Integer)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(250), nullable=False)
    verification_status: Mapped[str] = mapped_column(String(30), nullable=False, default="awaiting_legal_verification")
    __table_args__ = (Index("ix_payroll_minimum_wage_effective", "organization_id", "province", "employee_class", "effective_from", "effective_until"),)


class PayrollLoan(PayrollTenant, Timestamped, Base):
    __tablename__ = "payroll_loans"
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    loan_type: Mapped[str] = mapped_column(String(30), nullable=False, default="loan")
    principal: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    installment_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    remaining_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))


class PayrollLoanLedger(UUIDPrimaryKey, Base):
    __tablename__ = "payroll_loan_ledger"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    loan_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_loans.id", ondelete="RESTRICT"), nullable=False, index=True)
    payroll_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="RESTRICT"))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    entry_type: Mapped[str] = mapped_column(String(24), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(180), nullable=False, unique=True)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Reimbursement(PayrollTenant, Timestamped, Base):
    __tablename__ = "payroll_reimbursements"
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    description: Mapped[str] = mapped_column(String(1000), nullable=False)
    incurred_on: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    paid_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="RESTRICT"))


class PayrollVariable(PayrollTenant, Timestamped, Base):
    __tablename__ = "payroll_variables"
    period_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_periods.id", ondelete="RESTRICT"), nullable=False, index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    component_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("pay_components.id", ondelete="RESTRICT"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="RESTRICT"))


class PayrollRun(PayrollTenant, Timestamped, Base):
    __tablename__ = "payroll_runs"
    period_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_periods.id", ondelete="RESTRICT"), nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="draft", index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finalized_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accounting_status: Mapped[str] = mapped_column(String(24), nullable=False, default="not_posted")
    accounting_reference: Mapped[str | None] = mapped_column(String(200))
    payment_reference: Mapped[str | None] = mapped_column(String(200))
    payment_processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    warnings: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    compliance_overrides: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    __table_args__ = (UniqueConstraint("organization_id", "period_id", "revision", name="uq_payroll_run_period_revision"),
                      UniqueConstraint("organization_id", "payment_reference", name="uq_payroll_payment_reference"))


class PayrollItem(UUIDPrimaryKey, Base):
    __tablename__ = "payroll_items"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    salary_assignment_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("salary_assignments.id", ondelete="RESTRICT"), nullable=False)
    gross_earnings: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    taxable_income: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    income_tax: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    employee_statutory: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    employer_statutory: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    other_deductions: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    reimbursements: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    net_pay: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    employer_cost: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    __table_args__ = (UniqueConstraint("run_id", "employee_id", name="uq_payroll_item_employee"),)


class PayrollApproval(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "payroll_approvals"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    approver_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(1000))


class PayrollCorrection(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "payroll_corrections"
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    original_run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("payroll_runs.id", ondelete="RESTRICT"), nullable=False, index=True)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="RESTRICT"))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    correction_type: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
