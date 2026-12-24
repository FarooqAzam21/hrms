import uuid

from app.models import Base


def test_phase_zero_and_employee_table_inventory_and_uuid_primary_keys():
    expected = {
        "organizations", "organization_settings", "branches", "departments", "designations",
        "users", "organization_memberships", "roles", "permissions", "role_permissions",
        "user_roles", "refresh_tokens", "audit_logs",
        "employees", "employee_addresses", "employee_emergency_contacts", "employee_documents",
        "employee_employment_history", "employee_custom_fields", "employee_import_jobs",
        "attendance_policies", "attendance_sources", "attendance_devices", "shifts", "shift_assignments",
        "shift_schedules", "weekly_off_policies", "holiday_calendars", "holidays", "attendance_records",
        "attendance_events", "attendance_correction_requests", "attendance_correction_approvals", "leave_types",
        "leave_policies", "leave_policy_assignments", "employee_leave_balances", "leave_requests",
        "leave_approvals", "leave_ledger_entries", "overtime_policies", "overtime_records", "overtime_approvals",
        "workforce_task_runs",
            "payroll_companies", "payroll_calendars", "payroll_periods", "pay_components", "pay_structures",
            "pay_structure_lines", "salary_assignments", "salary_assignment_lines", "payroll_tax_configurations",
            "payroll_tax_slabs", "payroll_tax_adjustments", "payroll_statutory_rules", "payroll_minimum_wage_rules",
            "payroll_loans", "payroll_runs", "payroll_loan_ledger", "payroll_reimbursements", "payroll_variables",
            "payroll_items", "payroll_approvals", "payroll_corrections",
    }
    assert set(Base.metadata.tables) == expected
    for table in Base.metadata.tables.values():
        assert table.c.id.type.python_type is uuid.UUID
        assert table.c.id.primary_key


def test_tenant_foreign_keys_unique_keys_and_indexes_exist():
    tenant_tables = {"organization_settings", "branches", "departments", "designations", "roles", "audit_logs",
                     "employees", "employee_addresses", "employee_emergency_contacts", "employee_documents",
                     "employee_employment_history", "employee_custom_fields", "employee_import_jobs"}
    tenant_tables |= {"attendance_policies", "attendance_sources", "attendance_devices", "shifts", "shift_assignments",
                      "shift_schedules", "weekly_off_policies", "holiday_calendars", "holidays", "attendance_records",
                      "attendance_correction_requests", "leave_types", "leave_policies", "leave_policy_assignments",
                      "employee_leave_balances", "leave_requests", "overtime_policies", "overtime_records"}
    tenant_tables |= {"workforce_task_runs"}
    for name in tenant_tables:
        table = Base.metadata.tables[name]
        assert "organization_id" in table.c
        assert any(fk.target_fullname == "organizations.id" for fk in table.c.organization_id.foreign_keys)
        assert any(index.columns.contains_column(table.c.organization_id) for index in table.indexes)

    branches = Base.metadata.tables["branches"]
    assert any({column.name for column in constraint.columns} == {"organization_id", "code"}
               for constraint in branches.constraints if constraint.__class__.__name__ == "UniqueConstraint")
    departments = Base.metadata.tables["departments"]
    assert any(fk.target_fullname == "branches.id" for fk in departments.c.branch_id.foreign_keys)
    assert any(index.columns.contains_column(departments.c.branch_id) for index in departments.indexes)
    assert Base.metadata.tables["refresh_tokens"].c.token_hash.unique
    assert Base.metadata.tables["audit_logs"].c.organization_id.index
    employees = Base.metadata.tables["employees"]
    assert any({column.name for column in constraint.columns} == {"organization_id", "employee_number"}
               for constraint in employees.constraints if constraint.__class__.__name__ == "UniqueConstraint")
    assert any(fk.target_fullname == "employees.id" for fk in employees.c.reporting_manager_id.foreign_keys)
    leave_ledger = Base.metadata.tables["leave_ledger_entries"]
    assert leave_ledger.c.idempotency_key.unique
    assert any(fk.target_fullname == "employees.id" for fk in leave_ledger.c.employee_id.foreign_keys)
    assert any({column.name for column in constraint.columns} == {
        "organization_id", "employee_id", "work_date"
    } for constraint in Base.metadata.tables["attendance_records"].constraints
               if constraint.__class__.__name__ == "UniqueConstraint")
