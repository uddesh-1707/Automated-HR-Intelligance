"""Payslip PDF (A4) rendered from HTML with PyMuPDF, which the backend already depends on for resume parsing."""

import calendar
from html import escape

import pymupdf

from app.schemas.payroll import PayrollSettings, PayslipRead
from app.services.payroll_rules import amount_in_words, indian_format

CSS = """
* { font-family: sans-serif; }
body { font-size: 9pt; color: #1d2433; }
h1 { font-size: 15pt; margin: 0; }
.muted { color: #667085; }
.head { border-bottom: 2px solid #4b3fd6; padding-bottom: 6px; margin-bottom: 10px; }
.title { font-size: 11pt; font-weight: bold; margin: 8px 0 6px 0; }
table { width: 100%; border-collapse: collapse; }
td, th { padding: 4px 6px; border: 1px solid #d0d5dd; vertical-align: top; }
th { background-color: #eef0fb; text-align: left; }
.num { text-align: right; }
.total td { font-weight: bold; background-color: #f6f7fb; }
.net { margin-top: 10px; padding: 8px; border: 1px solid #4b3fd6; background-color: #f3f1ff; }
.net b { font-size: 12pt; }
.foot { margin-top: 12px; font-size: 7.5pt; color: #667085; }
"""


def _money(value: int) -> str:
    return f"&#8377; {indian_format(value)}"  # ₹


def _days(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}"


def render_payslip(slip: PayslipRead, settings: PayrollSettings) -> bytes:
    year, number = int(slip.month[:4]), int(slip.month[5:7])
    period = f"{calendar.month_name[number]} {year}"
    e = escape  # every value that came from a user is escaped before it goes into the HTML

    details = [
        ("Employee code", slip.employee_code), ("Name", slip.full_name), ("Designation", slip.designation or "—"),
        ("Department", slip.department_name or "—"), ("Date of joining", slip.date_of_joining), ("PAN", slip.pan or "Not provided"),
        ("UAN", slip.uan or "—"), ("Bank account", f"XXXX{slip.bank_account_last4}" if slip.bank_account_last4 else "—"),
        ("Days in month", _days(slip.days_in_month)), ("Paid days", _days(slip.paid_days)), ("Loss of pay days", _days(slip.lop_days)),
        ("Tax regime", "New regime" if slip.tax_regime == "new" else "Old regime"),
    ]
    detail_rows = "".join(
        f"<tr><th>{e(details[i][0])}</th><td>{e(str(details[i][1]))}</td>"
        + (f"<th>{e(details[i + 1][0])}</th><td>{e(str(details[i + 1][1]))}</td>" if i + 1 < len(details) else "<td></td><td></td>")
        + "</tr>"
        for i in range(0, len(details), 2)
    )
    earnings = [("Basic", slip.earnings["basic"], slip.structure.basic), ("House rent allowance", slip.earnings["hra"], slip.structure.hra),
                ("Special allowance", slip.earnings["special_allowance"], slip.structure.special_allowance)]
    # Rates are editable in settings and PF can be switched off per person, so the labels carry no percentages.
    deductions = [("Provident fund", slip.deductions["pf"]), ("ESI", slip.deductions["esi"]),
                  ("Professional tax", slip.deductions["professional_tax"]), ("Income tax (TDS)", slip.deductions["tds"])]
    lines = ""
    for index in range(max(len(earnings), len(deductions))):
        left = earnings[index] if index < len(earnings) else None
        right = deductions[index] if index < len(deductions) else None
        lines += "<tr>" + (
            f"<td>{left[0]}</td><td class='num'>{_money(left[2])}</td><td class='num'>{_money(left[1])}</td>" if left else "<td></td><td></td><td></td>"
        ) + (f"<td>{right[0]}</td><td class='num'>{_money(right[1])}</td>" if right else "<td></td><td></td>") + "</tr>"

    html = f"""
    <div class="head">
      <h1>{e(settings.company_name)}</h1>
      <div class="muted">{e(settings.company_address)}</div>
    </div>
    <div class="title">Payslip for {period}</div>
    <table>{detail_rows}</table>
    <div class="title">Earnings and deductions</div>
    <table>
      <tr><th>Earnings</th><th class="num">Full month</th><th class="num">Earned</th><th>Deductions</th><th class="num">Amount</th></tr>
      {lines}
      <tr class="total"><td>Gross earnings</td><td class="num">{_money(slip.structure.gross)}</td><td class="num">{_money(slip.gross_earnings)}</td>
        <td>Total deductions</td><td class="num">{_money(slip.total_deductions)}</td></tr>
    </table>
    <div class="net">Net pay: <b>{_money(slip.net_pay)}</b><br/><span class="muted">{e(amount_in_words(slip.net_pay))}</span></div>
    <div class="title">Employer contributions (not part of take-home pay)</div>
    <table><tr><td>Provident fund (employer)</td><td class="num">{_money(slip.employer_contributions["pf"])}</td>
      <td>ESI (employer)</td><td class="num">{_money(slip.employer_contributions["esi"])}</td></tr></table>
    <div class="title">Income tax projection for the financial year</div>
    <table><tr><td>Projected gross salary</td><td class="num">{_money(slip.tax_projection["projected_annual_gross"])}</td>
      <td>Taxable income</td><td class="num">{_money(slip.tax_projection["taxable_income"])}</td></tr>
      <tr><td>Projected tax for the year</td><td class="num">{_money(slip.tax_projection["annual_tax"])}</td>
      <td>TDS deducted earlier this year</td><td class="num">{_money(slip.tax_projection["tds_paid_before"])}</td></tr></table>
    <div class="foot">This is a computer-generated payslip and does not need a signature. Amounts are in Indian rupees.</div>
    """
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)  # A4 in points
    page.insert_htmlbox(page.rect + (36, 36, -36, -36), html, css=CSS)
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data
