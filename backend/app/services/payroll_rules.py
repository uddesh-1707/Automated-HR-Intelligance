"""Indian payroll arithmetic as pure functions (no database), so every rupee can be unit-tested.

Conventions:
- Amounts are whole rupees, rounded half-up. ESI contributions round *up* to the next rupee, as ESIC requires.
- Components are pro-rated by paid days / calendar days in the month (paid days come from attendance: LOP excluded).
- TDS: project the financial year's salary, compute the year's tax, subtract tax already deducted this year and
  spread the rest evenly over the months left (including this one).

Simplifications (documented in CLAUDE.md): no surcharge marginal relief, earlier income only via the opening balance,
no perquisites, ESI eligibility is checked every month rather than per contribution period, and PT rules are
the common rates for men (some states exempt women up to a higher limit).
"""

import math
from decimal import ROUND_HALF_UP, Decimal

from app.schemas.payroll import PayrollSettings, ProfessionalTaxRule, SalaryStructure, TaxRule


def rupees(value: float) -> int:
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def round_up(value: float) -> int:
    return math.ceil(round(value, 6))  # round(…, 6) first so binary noise such as 136.0000001 does not add a rupee


def salary_structure(annual_ctc: int, settings: PayrollSettings, pf_applicable: bool) -> SalaryStructure:
    monthly_ctc = rupees(annual_ctc / 12)
    basic = rupees(monthly_ctc * settings.basic_percent_of_ctc / 100)
    employer_pf = rupees(min(basic, settings.pf_wage_ceiling) * settings.pf_rate / 100) if pf_applicable else 0
    remaining = monthly_ctc - employer_pf
    gross_if_esi = remaining / (1 + settings.esi_employer_rate / 100)
    esi_applicable = settings.esi_employer_rate > 0 and gross_if_esi <= settings.esi_wage_limit
    gross = rupees(gross_if_esi) if esi_applicable else remaining
    employer_esi = remaining - gross if esi_applicable else 0
    basic = min(basic, gross)
    hra = min(rupees(basic * settings.hra_percent_of_basic / 100), gross - basic)
    return SalaryStructure(
        annual_ctc=annual_ctc, monthly_ctc=monthly_ctc, basic=basic, hra=hra, special_allowance=gross - basic - hra,
        gross=gross, employer_pf=employer_pf, employer_esi=employer_esi, esi_applicable=esi_applicable,
    )


def professional_tax(rule: ProfessionalTaxRule | None, monthly_gross: int, month_number: int) -> int:
    if rule is None or not rule.slabs or monthly_gross <= 0:
        return 0
    for index, slab in enumerate(rule.slabs):
        if slab.up_to is None or monthly_gross <= slab.up_to:
            top = index == len(rule.slabs) - 1
            if top and month_number == 2 and rule.february_amount is not None:
                return rule.february_amount
            return slab.amount
    return 0


def income_tax(taxable: int, rule: TaxRule) -> int:
    """Annual tax including rebate (87A), surcharge and health & education cess, rounded to the rupee."""
    taxable = max(0, taxable)
    tax, lower = 0.0, 0
    for slab in rule.slabs:
        upper = slab.up_to if slab.up_to is not None else taxable
        if taxable > lower:
            tax += (min(taxable, upper) - lower) * slab.rate / 100
        if slab.up_to is None or taxable <= slab.up_to:
            break
        lower = slab.up_to
    if taxable <= rule.rebate_limit:
        tax -= min(tax, rule.rebate_max)
    elif rule.rebate_marginal_relief:
        tax = min(tax, taxable - rule.rebate_limit)
    surcharge_rate = max((s.rate for s in rule.surcharge if taxable > s.above), default=0)
    tax += tax * surcharge_rate / 100
    tax += tax * rule.cess_rate / 100
    return rupees(tax)


def months_left_in_financial_year(month_number: int) -> int:
    """Including the given month. April = 12 … March = 1."""
    return (3 - month_number) % 12 + 1


def calculate_month(
    *,
    structure: SalaryStructure,
    month: str,
    days_in_month: int,
    paid_days: float,
    settings: PayrollSettings,
    tax_regime: str,
    pt_state: str | None,
    pf_applicable: bool,
    old_regime_deductions: int,
    ytd_gross: int,
    ytd_tds: int,
    ytd_professional_tax: int,
    months_employed_left: int | None = None,
) -> dict:
    """One employee's month. ytd_* are totals from finalized payslips earlier in the same financial year.

    months_employed_left: months of this financial year the person will still be paid in, including this one. Pass it
    when they have an exit date before March, so salary is not projected past it and the last payslip collects the
    rest of the year's tax.
    """
    month_number = int(month[5:7])
    factor = max(0.0, min(paid_days, days_in_month)) / days_in_month
    earnings = {
        "basic": rupees(structure.basic * factor),
        "hra": rupees(structure.hra * factor),
        "special_allowance": rupees(structure.special_allowance * factor),
    }
    gross = sum(earnings.values())
    pf_wage = min(earnings["basic"], settings.pf_wage_ceiling)
    employee_pf = rupees(pf_wage * settings.pf_rate / 100) if pf_applicable else 0
    employer_pf = employee_pf
    employee_esi = round_up(gross * settings.esi_employee_rate / 100) if structure.esi_applicable else 0
    employer_esi = round_up(gross * settings.esi_employer_rate / 100) if structure.esi_applicable else 0
    pt = professional_tax(settings.professional_tax.get(pt_state) if pt_state else None, gross, month_number)

    rule = settings.tax_rules[tax_regime]
    months_left = months_left_in_financial_year(month_number)
    if months_employed_left is not None:
        months_left = max(1, min(months_left, months_employed_left))
    projected_gross = ytd_gross + gross + structure.gross * (months_left - 1)
    deductions = rule.standard_deduction
    if rule.allow_professional_tax_deduction:
        full_month_pt = professional_tax(settings.professional_tax.get(pt_state) if pt_state else None, structure.gross, 1)
        deductions += min(2500, ytd_professional_tax + pt + full_month_pt * (months_left - 1))
    if tax_regime == "old":
        deductions += old_regime_deductions
    taxable = max(0, projected_gross - deductions)
    annual_tax = income_tax(taxable, rule)
    tds = rupees(max(0, annual_tax - ytd_tds) / months_left) if gross > 0 else 0
    tds = min(tds, max(0, gross - employee_pf - employee_esi - pt))  # never push net pay below zero

    total_deductions = employee_pf + employee_esi + pt + tds
    return {
        "earnings": earnings,
        "gross_earnings": gross,
        "deductions": {"pf": employee_pf, "esi": employee_esi, "professional_tax": pt, "tds": tds},
        "total_deductions": total_deductions,
        "employer_contributions": {"pf": employer_pf, "esi": employer_esi},
        "net_pay": gross - total_deductions,
        "tax_projection": {
            "projected_annual_gross": projected_gross, "taxable_income": taxable, "annual_tax": annual_tax,
            "tds_paid_before": ytd_tds, "months_remaining": months_left,
        },
    }


_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _below_hundred(n: int) -> str:
    return _ONES[n] if n < 20 else f"{_TENS[n // 10]} {_ONES[n % 10]}".strip()


def _below_thousand(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    parts = [f"{_ONES[hundreds]} Hundred"] if hundreds else []
    if rest:
        parts.append(_below_hundred(rest))
    return " ".join(parts)


def amount_in_words(amount: int) -> str:
    """Indian numbering: 1,23,45,678 -> One Crore Twenty Three Lakh Forty Five Thousand Six Hundred Seventy Eight."""
    if amount == 0:
        return "Zero Rupees Only"
    crore, rest = divmod(amount, 10_000_000)
    lakh, rest = divmod(rest, 100_000)
    thousand, rest = divmod(rest, 1000)
    parts = []
    if crore:
        parts.append(f"{amount_in_words(crore).removesuffix(' Rupees Only')} Crore")
    if lakh:
        parts.append(f"{_below_hundred(lakh)} Lakh")
    if thousand:
        parts.append(f"{_below_hundred(thousand)} Thousand")
    if rest:
        parts.append(_below_thousand(rest))
    return " ".join(parts) + " Rupees Only"


def indian_format(amount: int) -> str:
    """12345678 -> 1,23,45,678"""
    sign, digits = ("-" if amount < 0 else ""), str(abs(amount))
    if len(digits) <= 3:
        return sign + digits
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return sign + ",".join(groups + [tail])
