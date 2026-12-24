from datetime import date
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
import os
from types import SimpleNamespace

import pytest

from app.schemas.payroll import StatutoryRuleCreate
from app.services.payroll_engine import _period_tax_year
from app.api.payroll import payroll_finalization_blockers, payroll_report_rows
from app.services.payroll import (component_amount, evaluate_formula, gross_to_net, money,
                                  progressive_tax, projected_period_tax, prorated_monthly_amount,
                                  statutory_contribution)


def test_tax_slabs_use_configured_decimal_rates_and_boundaries():
    slabs = [
        {"lower_bound": "0", "upper_bound": "600000", "base_tax": "0", "marginal_rate": "0"},
        {"lower_bound": "600000", "upper_bound": "1200000", "base_tax": "0", "marginal_rate": "0.01"},
        {"lower_bound": "1200000", "upper_bound": "2200000", "base_tax": "6000", "marginal_rate": "0.11"},
        {"lower_bound": "2200000", "upper_bound": None, "base_tax": "116000", "marginal_rate": "0.20"},
    ]
    assert progressive_tax(Decimal("600000"), slabs) == Decimal("0.00")
    assert progressive_tax(Decimal("900000"), slabs) == Decimal("3000.00")
    assert progressive_tax(Decimal("1700000"), slabs) == Decimal("61000.00")
    assert progressive_tax(Decimal("2700000"), slabs) == Decimal("216000.00")


def test_salary_component_arithmetic_is_decimal_and_explicitly_rounded():
    assert money(Decimal("1.005")) == Decimal("1.01")
    assert component_amount(calculation_type="fixed", amount=Decimal("1200.10"), rate=Decimal("0"),
                            formula=None, variables={}) == Decimal("1200.10")
    assert component_amount(calculation_type="percentage", amount=Decimal("0"), rate=Decimal("12.5"),
                            formula=None, variables={"basic_salary": Decimal("80000")}) == Decimal("10000.00")
    assert evaluate_formula("basic_salary * 0.1 + overtime_minutes * hourly_rate",
                            {"basic_salary": Decimal("100000"), "overtime_minutes": Decimal("60"),
                             "hourly_rate": Decimal("500")}) == Decimal("40000.00")


def test_salary_formula_rejects_function_calls_and_unknown_variables():
    with pytest.raises(ValueError):
        evaluate_formula("__import__('os').system('whoami')", {})
    with pytest.raises(ValueError):
        evaluate_formula("salary + 1", {})


def test_formula_rejects_boolean_literals_and_division_by_zero():
    with pytest.raises(ValueError):
        evaluate_formula("True + 1", {})
    with pytest.raises(ValueError):
        evaluate_formula("100 / 0", {})


def test_expected_joiner_and_termination_proration_values():
    monthly = Decimal("100000.00")
    assert prorated_monthly_amount(monthly, Decimal("15"), Decimal("30")) == Decimal("50000.00")
    assert prorated_monthly_amount(monthly, Decimal("10"), Decimal("31")) == Decimal("32258.06")
    assert prorated_monthly_amount(monthly, Decimal("31"), Decimal("30")) == Decimal("100000.00")


def test_projected_tax_reconciles_ytd_withholding_exactly():
    slabs = [
        {"lower_bound": "0", "upper_bound": "600000", "base_tax": "0", "marginal_rate": "0"},
        {"lower_bound": "600000", "upper_bound": None, "base_tax": "0", "marginal_rate": "0.01"},
    ]
    annual, current = projected_period_tax(
        current_taxable=Decimal("100000"), ytd_taxable=Decimal("300000"),
        ytd_tax_paid=Decimal("1500"), periods_remaining=6, slabs=slabs,
    )
    assert annual == Decimal("900000.00")
    assert current == Decimal("250.00")


def test_tax_credit_reduces_annual_liability_and_tax_year_changes_on_july_first():
    slabs = [
        {"lower_bound": "0", "upper_bound": "600000", "base_tax": "0", "marginal_rate": "0"},
        {"lower_bound": "600000", "upper_bound": None, "base_tax": "0", "marginal_rate": "0.01"},
    ]
    annual, current = projected_period_tax(
        current_taxable=Decimal("100000"), ytd_taxable=Decimal("300000"),
        ytd_tax_paid=Decimal("1500"), tax_credits=Decimal("600"),
        periods_remaining=6, slabs=slabs,
    )
    assert annual == Decimal("900000.00")
    assert current == Decimal("150.00")
    assert _period_tax_year(date(2026, 6, 30)) == 2026
    assert _period_tax_year(date(2026, 7, 1)) == 2027


def test_gross_to_net_and_employer_cost_expected_values():
    result = gross_to_net(
        gross=Decimal("100000"), income_tax=Decimal("5000"),
        employee_statutory=Decimal("5000"), other_deductions=Decimal("10000"),
        reimbursements=Decimal("2000"), employer_statutory=Decimal("6000"),
        employer_components=Decimal("1500"),
    )
    assert result == {
        "total_deductions": Decimal("20000.00"),
        "net_pay": Decimal("82000.00"),
        "employer_cost": Decimal("107500.00"),
    }


def test_configured_statutory_floor_ceiling_and_rate_expected_values():
    result = statutory_contribution(
        wage=Decimal("50000"), floor=Decimal("10000"), ceiling=Decimal("40000"),
        employer_rate=Decimal("0.06"), employee_rate=Decimal("0.01"),
    )
    assert result == {
        "wage_base": Decimal("40000.00"),
        "employer": Decimal("2400.00"),
        "employee": Decimal("400.00"),
    }


def test_provincial_rule_requires_matching_jurisdiction_and_province():
    common = {
        "scheme": "SESSI", "province": "Sindh", "effective_from": "2026-07-01",
        "source_url": "https://example.test/rule", "source_reference": "Test rule",
        "verification_status": "awaiting_legal_verification",
    }
    rule = StatutoryRuleCreate.model_validate(common)
    assert rule.jurisdiction == "sindh"
    with pytest.raises(ValueError):
        StatutoryRuleCreate.model_validate({**common, "jurisdiction": "punjab"})
    with pytest.raises(ValueError):
        StatutoryRuleCreate.model_validate({**common, "scheme": "EOBI"})


@pytest.mark.parametrize(("report_type", "name_key"), [
    ("department", "department_name"), ("branch", "branch_name"),
])
def test_named_payroll_summary_reports_reconcile_to_register(report_type, name_key):
    def item(name, gross, tax, employee_statutory, other, net, employer_cost):
        return SimpleNamespace(
            snapshot={name_key: name, "department_id": "d1", "branch_id": "b1"},
            gross_earnings=Decimal(gross), income_tax=Decimal(tax),
            employee_statutory=Decimal(employee_statutory), other_deductions=Decimal(other),
            net_pay=Decimal(net), employer_cost=Decimal(employer_cost),
        )

    rows = payroll_report_rows(report_type, [
        item("Engineering", "100000", "5000", "2000", "3000", "90000", "108000"),
        item("Engineering", "80000", "3000", "1000", "2000", "74000", "85000"),
        item(None, "50000", "0", "0", "0", "50000", "50000"),
    ])
    assert rows == [
        ["Engineering", 2, Decimal("180000"), Decimal("16000"), Decimal("164000"),
         Decimal("13000"), Decimal("193000")],
        ["Unassigned", 1, Decimal("50000"), Decimal("0"), Decimal("50000"),
         Decimal("0"), Decimal("50000")],
    ]


def test_payroll_finalization_blocks_missing_assignment_and_unverified_rules():
    warnings = [
        "EMP-1: no effective salary assignment; excluded",
        "EMP-2: EOBI rule is awaiting legal verification",
        "EMP-3: statutory wage base is below configured minimum wage",
    ]
    assert payroll_finalization_blockers(warnings) == warnings[:2]


def test_payroll_preview_expected_gross_tax_and_midperiod_salary_revision(client):
    account = client.post("/api/v1/auth/register", json={
        "email": "payroll-math@example.com", "full_name": "Payroll Math",
        "password": "payroll-math-test-password", "organization_name": "Payroll Math Org",
    })
    assert account.status_code == 201
    headers = {"Authorization": f"Bearer {account.json()['access_token']}"}
    organization = client.get("/api/v1/organizations", headers=headers).json()[0]
    headers["X-Organization-ID"] = organization["id"]

    employee = client.post("/api/v1/employees", headers=headers, json={
        "employee_number": "PAY-MATH-1", "first_name": "Expected", "last_name": "Value",
        "joining_date": "2026-12-01", "employment_type": "full_time",
    })
    assert employee.status_code == 201, employee.text
    company = client.post("/api/v1/payroll/companies", headers=headers,
                          json={"name": "Payroll Co", "code": "PAY-MATH"})
    calendar_row = client.post("/api/v1/payroll/calendars", headers=headers,
                               json={"name": "Monthly", "code": "PAY-MATH-MONTHLY",
                                     "period_type": "monthly", "proration_basis": "calendar_days"})
    period = client.post("/api/v1/payroll/periods", headers=headers, json={
        "calendar_id": calendar_row.json()["id"], "name": "December 2026",
        "period_start": "2026-12-01", "period_end": "2026-12-31", "pay_date": "2026-12-31",
    })
    component = client.post("/api/v1/payroll/components", headers=headers, json={
        "code": "HOUSING", "name": "Housing allowance", "component_type": "earning",
        "calculation_type": "fixed", "taxable": True, "included_in_gross": True,
        "statutory_wage": False, "show_on_payslip": True, "effective_from": "2026-01-01",
    })
    structure = client.post("/api/v1/payroll/structures", headers=headers, json={
        "code": "PAY-MATH-STRUCT", "name": "Math structure", "effective_from": "2026-01-01",
        "lines": [{"component_id": component.json()["id"], "amount": "20000", "rate": "0"}],
    })
    assignment = {
        "employee_id": employee.json()["id"], "company_id": company.json()["id"],
        "structure_id": structure.json()["id"], "province": "Sindh", "basic_salary": "100000",
        "effective_from": "2026-12-01", "reason": "Initial expected value fixture",
    }
    assert client.post("/api/v1/payroll/salary-assignments", headers=headers, json=assignment).status_code == 201
    tax = client.post("/api/v1/payroll/tax-configurations", headers=headers, json={
        "tax_year": 2027, "effective_from": "2026-07-01", "effective_until": "2027-06-30",
        "source_url": "https://example.test/tax", "source_reference": "Independent test schedule",
        "verification_status": "verified", "slabs": [
            {"lower_bound": "0", "upper_bound": "600000", "base_tax": "0", "marginal_rate": "0"},
            {"lower_bound": "600000", "upper_bound": None, "base_tax": "0", "marginal_rate": "0.01"},
        ],
    })
    assert tax.status_code == 201, tax.text
    bonus_component = client.post("/api/v1/payroll/components", headers=headers, json={
        "code": "BONUS", "name": "Bonus", "component_type": "earning", "calculation_type": "fixed",
        "taxable": True, "included_in_gross": True, "statutory_wage": False,
        "show_on_payslip": True, "effective_from": "2026-01-01",
    })
    variable = client.post("/api/v1/payroll/variables", headers=headers, json={
        "period_id": period.json()["id"], "employee_id": employee.json()["id"],
        "component_id": bonus_component.json()["id"], "amount": "5000", "reason": "Approved bonus fixture",
    })
    assert variable.status_code == 201, variable.text
    assert client.post(f"/api/v1/payroll/variables/{variable.json()['id']}/approve", headers=headers,
                       json={"reason": "Bonus reviewed"}).status_code == 200
    loan = client.post("/api/v1/payroll/loans", headers=headers, json={
        "employee_id": employee.json()["id"], "principal": "600", "installment_amount": "300",
        "starts_on": "2026-12-01", "reason": "Loan deduction fixture",
    })
    assert loan.status_code == 201, loan.text
    repayment_body = {"action": "manual_repayment", "amount": "100",
                      "idempotency_key": "payroll-test-manual-repay-1", "reason": "Cash repayment fixture"}
    repayment = client.post(f"/api/v1/payroll/loans/{loan.json()['id']}/adjustments",
                            headers=headers, json=repayment_body)
    assert repayment.status_code == 201
    assert Decimal(str(repayment.json()["remaining_balance"])) == Decimal("500.00")
    replay = client.post(f"/api/v1/payroll/loans/{loan.json()['id']}/adjustments",
                         headers=headers, json=repayment_body)
    assert replay.status_code == 201 and replay.json()["idempotent_replay"] is True
    ledger = client.get(f"/api/v1/payroll/loans/{loan.json()['id']}/ledger", headers=headers)
    assert ledger.status_code == 200 and len(ledger.json()) == 1
    reimbursement = client.post("/api/v1/payroll/reimbursements", headers=headers, json={
        "employee_id": employee.json()["id"], "amount": "2000", "description": "Travel receipt",
        "incurred_on": "2026-12-15",
    })
    assert reimbursement.status_code == 201, reimbursement.text
    assert client.post(f"/api/v1/payroll/reimbursements/{reimbursement.json()['id']}/approve", headers=headers,
                       json={"reason": "Receipt verified"}).status_code == 200
    statutory = client.post("/api/v1/payroll/statutory-rules", headers=headers, json={
        "scheme": "EOBI", "employee_class": "all", "employer_rate": "0.06",
        "employee_rate": "0", "wage_floor": "0", "wage_ceiling": "30000",
        "effective_from": "2026-07-01", "effective_until": "2027-06-30",
        "source_url": "https://example.test/eobi", "source_reference": "Independent EOBI test rule",
        "verification_status": "verified", "eligibility": {"eligible": True},
    })
    assert statutory.status_code == 201, statutory.text
    preview = client.post("/api/v1/payroll/preview", headers=headers, json={"period_id": period.json()["id"]})
    assert preview.status_code == 200, preview.text
    first = preview.json()["items"][0]
    assert first["gross_earnings"] == "125000.00"
    assert first["taxable_income"] == "125000.00"
    assert first["income_tax"] == "392.86"
    assert first["employee_statutory"] == "0.00"
    assert first["employer_statutory"] == "1800.00"
    assert first["other_deductions"] == "300.00"
    assert first["reimbursements"] == "2000.00"
    assert first["net_pay"] == "126307.14"

    revised = {**assignment, "basic_salary": "110000", "effective_from": "2026-12-16",
               "reason": "Approved midperiod salary revision"}
    assert client.post("/api/v1/payroll/salary-assignments", headers=headers, json=revised).status_code == 201
    revised_preview = client.post("/api/v1/payroll/preview", headers=headers,
                                  json={"period_id": period.json()["id"]})
    assert revised_preview.status_code == 200, revised_preview.text
    revised_item = revised_preview.json()["items"][0]
    assert revised_item["basic_salary"] == "105161.29"
    assert revised_item["gross_earnings"] == "130161.29"
    assert revised_item["income_tax"] == "444.47"
    assert revised_item["other_deductions"] == "300.00"
    assert revised_item["reimbursements"] == "2000.00"
    assert revised_item["net_pay"] == "131416.82"

    run_payload = {"period_id": period.json()["id"]}
    if os.environ.get("HRMS_TEST_DATABASE_URL"):
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: client.post(
                "/api/v1/payroll/runs", headers=headers, json=run_payload), range(2)))
        assert sorted(response.status_code for response in responses) == [201, 409]
        run = next(response for response in responses if response.status_code == 201)
    else:
        run = client.post("/api/v1/payroll/runs", headers=headers, json=run_payload)
        assert run.status_code == 201, run.text
    tax_report = client.get(f"/api/v1/payroll/runs/{run.json()['id']}/reports/tax.csv", headers=headers)
    assert tax_report.status_code == 200
    assert "PAY-MATH-1,Expected Value,2027,130161.29,444.47" in tax_report.text
    eobi_report = client.get(f"/api/v1/payroll/runs/{run.json()['id']}/reports/eobi.csv", headers=headers)
    assert eobi_report.status_code == 200 and "Independent EOBI test rule" in eobi_report.text
    workbook = client.get(f"/api/v1/payroll/runs/{run.json()['id']}/register.xlsx", headers=headers)
    assert workbook.status_code == 200 and workbook.content.startswith(b"PK")
    duplicate = client.post("/api/v1/payroll/runs", headers=headers, json={"period_id": period.json()["id"]})
    assert duplicate.status_code == 409


def test_payroll_owner_endpoint_and_tenant_scoping(client):
    registered = client.post("/api/v1/auth/register", json={
        "email": "payroll-owner@example.com", "full_name": "Payroll Owner",
        "password": "payroll-owner-test-password", "organization_name": "Payroll Tenant",
    })
    assert registered.status_code == 201
    token = registered.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    org = client.get("/api/v1/organizations", headers=headers).json()[0]
    headers["X-Organization-ID"] = org["id"]
    assert client.get("/api/v1/payroll/bootstrap", headers=headers).status_code == 200
    created = client.post("/api/v1/payroll/companies", headers=headers,
                          json={"name": "Payroll Company", "code": "PAYCO"})
    assert created.status_code == 201
    foreign = client.get("/api/v1/payroll/bootstrap", headers={**headers, "X-Organization-ID": "00000000-0000-0000-0000-000000000001"})
    assert foreign.status_code == 404
    assert client.get("/api/v1/payroll/bootstrap").status_code == 401

