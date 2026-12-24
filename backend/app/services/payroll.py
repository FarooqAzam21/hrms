import ast
import operator
from decimal import Decimal, DecimalException, ROUND_HALF_UP

CENT = Decimal("0.01")
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def money(value: Decimal | int | str) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def prorated_monthly_amount(monthly_amount: Decimal, active_days: Decimal, period_days: Decimal) -> Decimal:
    if period_days <= 0 or active_days < 0:
        raise ValueError("Proration days must be non-negative and the period must contain payable days")
    return money(Decimal(monthly_amount) * min(active_days, period_days) / period_days)


def projected_period_tax(*, current_taxable: Decimal, ytd_taxable: Decimal, ytd_tax_paid: Decimal,
                         periods_remaining: int, slabs: list[dict],
                         tax_credits: Decimal = Decimal("0"),
                         surcharge_threshold: Decimal | None = None,
                         surcharge_rate: Decimal = Decimal("0")) -> tuple[Decimal, Decimal]:
    if periods_remaining < 1:
        raise ValueError("At least one payroll period must remain")
    annual_projection = Decimal(ytd_taxable) + Decimal(current_taxable) * periods_remaining
    annual_liability = progressive_tax(annual_projection, slabs)
    if surcharge_threshold is not None and annual_projection > surcharge_threshold:
        annual_liability += money(annual_liability * surcharge_rate)
    annual_liability = max(Decimal("0"), annual_liability - Decimal(tax_credits))
    due = max(Decimal("0"), annual_liability - Decimal(ytd_tax_paid))
    return annual_projection, money(due / periods_remaining)


def gross_to_net(*, gross: Decimal, income_tax: Decimal, employee_statutory: Decimal,
                 other_deductions: Decimal, reimbursements: Decimal,
                 employer_statutory: Decimal, employer_components: Decimal = Decimal("0")) -> dict[str, Decimal]:
    values = (gross, income_tax, employee_statutory, other_deductions, reimbursements,
              employer_statutory, employer_components)
    if any(Decimal(value) < 0 for value in values):
        raise ValueError("Payroll amounts cannot be negative")
    total_deductions = money(income_tax + employee_statutory + other_deductions)
    return {
        "total_deductions": total_deductions,
        "net_pay": money(gross + reimbursements - total_deductions),
        "employer_cost": money(gross + employer_statutory + employer_components),
    }


def statutory_contribution(*, wage: Decimal, floor: Decimal, ceiling: Decimal | None,
                           employer_rate: Decimal, employee_rate: Decimal) -> dict[str, Decimal]:
    base = max(Decimal(floor), Decimal(wage))
    if ceiling is not None:
        if Decimal(ceiling) < Decimal(floor):
            raise ValueError("Statutory wage ceiling cannot be lower than its floor")
        base = min(base, Decimal(ceiling))
    return {"wage_base": money(base), "employer": money(base * Decimal(employer_rate)),
            "employee": money(base * Decimal(employee_rate))}


def progressive_tax(annual_taxable: Decimal, slabs: list[dict]) -> Decimal:
    """Apply a configured piecewise marginal-rate table; never embeds statutory rates."""
    income = max(Decimal("0"), Decimal(annual_taxable))
    for slab in sorted(slabs, key=lambda item: Decimal(item["lower_bound"])):
        lower = Decimal(slab["lower_bound"])
        upper = Decimal(slab["upper_bound"]) if slab.get("upper_bound") is not None else None
        if income >= lower and (upper is None or income <= upper):
            return money(Decimal(slab["base_tax"]) + (income - lower) * Decimal(slab["marginal_rate"]))
    return Decimal("0.00")


def evaluate_formula(source: str, variables: dict[str, Decimal]) -> Decimal:
    """Evaluate a deliberately small arithmetic grammar; Python eval is never used."""
    root = ast.parse(source, mode="eval").body

    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return Decimal(str(node.value))
        if isinstance(node, ast.Name) and node.id in variables:
            return Decimal(variables[node.id])
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = visit(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](visit(node.left), visit(node.right))
        raise ValueError("Formula contains an unsupported operation or variable")

    try:
        return money(visit(root))
    except (DecimalException, ZeroDivisionError, OverflowError) as exc:
        raise ValueError("Formula calculation is outside the supported numeric range") from exc


def component_amount(*, calculation_type: str, amount: Decimal, rate: Decimal, formula: str | None,
                     variables: dict[str, Decimal]) -> Decimal:
    if calculation_type == "fixed":
        result = Decimal(amount)
    elif calculation_type == "percentage":
        result = Decimal(variables.get("basic_salary", Decimal("0"))) * Decimal(rate) / Decimal("100")
    elif calculation_type == "formula" and formula:
        result = evaluate_formula(formula, variables)
    else:
        raise ValueError("Component configuration is incomplete")
    if result < 0:
        raise ValueError("A salary component cannot calculate a negative amount")
    return money(result)

