from decimal import Decimal


class AccountingNotConfigured(RuntimeError):
    """Raised until an organization connects an accounting ledger and mappings."""


def payroll_journal_lines(items: list[dict], account_mapping: dict[str, str]) -> list[dict]:
    """Build balanced payroll journal lines; deliberately does not post to a ledger."""
    required = {"salary_expense", "reimbursement_expense", "employer_contribution_expense",
                "income_tax_payable", "statutory_payable", "employee_deductions_payable", "net_salary_payable"}
    if required - set(account_mapping):
        raise AccountingNotConfigured("Payroll accounting mappings and a ledger integration are required")
    totals = {key: Decimal("0") for key in required}
    for item in items:
        totals["salary_expense"] += Decimal(item["gross_earnings"])
        totals["reimbursement_expense"] += Decimal(item["reimbursements"])
        totals["employer_contribution_expense"] += Decimal(item["employer_statutory"])
        totals["income_tax_payable"] += Decimal(item["income_tax"])
        totals["statutory_payable"] += Decimal(item["employee_statutory"]) + Decimal(item["employer_statutory"])
        totals["employee_deductions_payable"] += Decimal(item["other_deductions"])
        totals["net_salary_payable"] += Decimal(item["net_pay"])
    debits = {"salary_expense", "reimbursement_expense", "employer_contribution_expense"}
    lines = [{"account": account_mapping[key], "debit": totals[key] if key in debits else Decimal("0"),
              "credit": Decimal("0") if key in debits else totals[key], "source": key}
             for key in sorted(required)]
    debit_total = sum((line["debit"] for line in lines), Decimal("0"))
    credit_total = sum((line["credit"] for line in lines), Decimal("0"))
    if debit_total != credit_total:
        raise ValueError("Payroll journal is not balanced")
    return lines
