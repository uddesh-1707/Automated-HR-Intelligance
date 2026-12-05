"""Payroll request/response models (India). Money is whole rupees (int). The financial year runs April to March."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

TaxRegime = Literal["new", "old"]
RunStatus = Literal["draft", "finalized"]


class Slab(BaseModel):
    up_to: int | None = Field(default=None, ge=0)  # inclusive upper bound; None = no upper bound
    amount: int = Field(ge=0)


class ProfessionalTaxRule(BaseModel):
    name: str
    slabs: list[Slab] = Field(default_factory=list)  # monthly gross -> PT; empty list = no professional tax
    february_amount: int | None = Field(default=None, ge=0)  # replaces the top slab's amount in February (e.g. MH, KA)

    @field_validator("slabs")
    @classmethod
    def ordered(cls, slabs: list[Slab]) -> list[Slab]:
        bounds = [s.up_to for s in slabs]
        if slabs and (bounds[-1] is not None or any(b is None for b in bounds[:-1]) or bounds[:-1] != sorted(bounds[:-1])):
            raise ValueError("Professional tax slabs must be in ascending order and end with an open-ended slab.")
        return slabs


class TaxSlab(BaseModel):
    up_to: int | None = Field(default=None, ge=0)
    rate: float = Field(ge=0, le=100)  # percent


class Surcharge(BaseModel):
    above: int = Field(ge=0)
    rate: float = Field(ge=0, le=100)


class TaxRule(BaseModel):
    label: str
    standard_deduction: int = Field(ge=0)
    slabs: list[TaxSlab]
    rebate_limit: int = Field(ge=0)  # section 87A: taxable income up to this gets the rebate
    rebate_max: int = Field(ge=0)
    rebate_marginal_relief: bool = False  # new regime: tax may not exceed the income above the rebate limit
    surcharge: list[Surcharge] = Field(default_factory=list)
    cess_rate: float = Field(default=4, ge=0, le=100)
    allow_professional_tax_deduction: bool = False  # section 16(iii): old regime only


def default_professional_tax() -> dict[str, ProfessionalTaxRule]:
    """Common state slabs for salaried men (monthly). States change these; admins should verify for their location."""
    return {
        "MH": ProfessionalTaxRule(name="Maharashtra", slabs=[Slab(up_to=7500, amount=0), Slab(up_to=10000, amount=175), Slab(amount=200)], february_amount=300),
        "KA": ProfessionalTaxRule(name="Karnataka", slabs=[Slab(up_to=24999, amount=0), Slab(amount=200)], february_amount=300),
        "TS": ProfessionalTaxRule(name="Telangana", slabs=[Slab(up_to=15000, amount=0), Slab(up_to=20000, amount=150), Slab(amount=200)]),
        "WB": ProfessionalTaxRule(name="West Bengal", slabs=[Slab(up_to=10000, amount=0), Slab(up_to=15000, amount=110), Slab(up_to=25000, amount=130), Slab(up_to=40000, amount=150), Slab(amount=200)]),
        "GJ": ProfessionalTaxRule(name="Gujarat", slabs=[Slab(up_to=11999, amount=0), Slab(amount=200)]),
        "DL": ProfessionalTaxRule(name="Delhi (no professional tax)"),
        "HR": ProfessionalTaxRule(name="Haryana (no professional tax)"),
        "UP": ProfessionalTaxRule(name="Uttar Pradesh (no professional tax)"),
        "RJ": ProfessionalTaxRule(name="Rajasthan (no professional tax)"),
    }


def default_tax_rules() -> dict[str, TaxRule]:
    """Income-tax rules for salaried individuals below 60, FY 2025-26 (Budget 2025). Verify before using for a later year."""
    return {
        "new": TaxRule(
            label="New regime, FY 2025-26 (section 115BAC)",
            standard_deduction=75000,
            slabs=[TaxSlab(up_to=400000, rate=0), TaxSlab(up_to=800000, rate=5), TaxSlab(up_to=1200000, rate=10),
                   TaxSlab(up_to=1600000, rate=15), TaxSlab(up_to=2000000, rate=20), TaxSlab(up_to=2400000, rate=25), TaxSlab(rate=30)],
            rebate_limit=1200000, rebate_max=60000, rebate_marginal_relief=True,
            surcharge=[Surcharge(above=5000000, rate=10), Surcharge(above=10000000, rate=15), Surcharge(above=20000000, rate=25)],
        ),
        "old": TaxRule(
            label="Old regime, FY 2025-26",
            standard_deduction=50000,
            slabs=[TaxSlab(up_to=250000, rate=0), TaxSlab(up_to=500000, rate=5), TaxSlab(up_to=1000000, rate=20), TaxSlab(rate=30)],
            rebate_limit=500000, rebate_max=12500,
            surcharge=[Surcharge(above=5000000, rate=10), Surcharge(above=10000000, rate=15), Surcharge(above=20000000, rate=25), Surcharge(above=50000000, rate=37)],
            allow_professional_tax_deduction=True,
        ),
    }


class PayrollSettings(BaseModel):
    company_name: str = Field(default="Company name not set", min_length=2, max_length=160)
    company_address: str = Field(default="", max_length=300)
    basic_percent_of_ctc: float = Field(default=50, gt=0, le=100)  # Labour Codes: wages must be at least 50% of pay
    hra_percent_of_basic: float = Field(default=40, ge=0, le=100)  # 50% is common for metro cities
    pf_rate: float = Field(default=12, ge=0, le=100)
    pf_wage_ceiling: int = Field(default=15000, ge=0)
    esi_wage_limit: int = Field(default=21000, ge=0)
    esi_employee_rate: float = Field(default=0.75, ge=0, le=100)
    esi_employer_rate: float = Field(default=3.25, ge=0, le=100)
    professional_tax: dict[str, ProfessionalTaxRule] = Field(default_factory=default_professional_tax)
    tax_rules: dict[str, TaxRule] = Field(default_factory=default_tax_rules)

    @model_validator(mode="after")
    def both_regimes(self) -> "PayrollSettings":
        if set(self.tax_rules) != {"new", "old"}:
            raise ValueError("Tax rules must define both the new and the old regime.")
        return self


class PayrollSettingsUpdate(BaseModel):
    company_name: str | None = Field(default=None, min_length=2, max_length=160)
    company_address: str | None = Field(default=None, max_length=300)
    basic_percent_of_ctc: float | None = Field(default=None, gt=0, le=100)
    hra_percent_of_basic: float | None = Field(default=None, ge=0, le=100)
    pf_rate: float | None = Field(default=None, ge=0, le=100)
    pf_wage_ceiling: int | None = Field(default=None, ge=0)
    esi_wage_limit: int | None = Field(default=None, ge=0)
    esi_employee_rate: float | None = Field(default=None, ge=0, le=100)
    esi_employer_rate: float | None = Field(default=None, ge=0, le=100)
    professional_tax: dict[str, ProfessionalTaxRule] | None = None
    tax_rules: dict[str, TaxRule] | None = None


class PayrollProfile(BaseModel):
    """Per-employee payroll details. Admin-only, like salary."""

    tax_regime: TaxRegime = "new"
    pt_state: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    pf_applicable: bool = True
    old_regime_deductions: int = Field(default=0, ge=0, le=10_000_000)  # e.g. 80C/80D total declared for the year
    pan: str | None = Field(default=None, pattern=r"^[A-Z]{5}[0-9]{4}[A-Z]$")
    uan: str | None = Field(default=None, pattern=r"^\d{12}$")
    bank_account: str | None = Field(default=None, pattern=r"^\d{6,18}$")
    ifsc: str | None = Field(default=None, pattern=r"^[A-Z]{4}0[A-Z0-9]{6}$")
    # Salary and TDS for a financial year paid outside this system (earlier payroll software or a previous employer).
    opening_fy: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")  # e.g. "2026-27"
    opening_gross: int = Field(default=0, ge=0)
    opening_tds: int = Field(default=0, ge=0)

    @field_validator("pan", "ifsc", "pt_state", mode="before")
    @classmethod
    def upper(cls, value):
        return value.strip().upper() if isinstance(value, str) and value.strip() else None

    @field_validator("uan", "bank_account", mode="before")
    @classmethod
    def digits(cls, value):
        if isinstance(value, int) and not isinstance(value, bool):
            value = str(value)  # a number sent as JSON is still a UAN or account number, not "no value"
        if isinstance(value, str):
            return value.replace(" ", "") or None
        return value  # anything else fails the pattern with a readable 422 instead of being saved as empty


class SalaryStructure(BaseModel):
    """Full-month structure derived from annual CTC."""

    annual_ctc: int
    monthly_ctc: int
    basic: int
    hra: int
    special_allowance: int
    gross: int
    employer_pf: int
    employer_esi: int
    esi_applicable: bool


class PayslipRead(BaseModel):
    id: str
    run_id: str
    month: str
    status: RunStatus
    employee_id: str
    employee_code: str
    full_name: str
    designation: str | None = None
    department_name: str | None = None
    date_of_joining: str
    pan: str | None = None
    uan: str | None = None
    bank_account_last4: str | None = None
    tax_regime: TaxRegime
    pt_state: str | None = None
    days_in_month: int
    employed_days: int
    paid_days: float
    lop_days: float
    structure: SalaryStructure
    earnings: dict[str, int]  # basic, hra, special_allowance
    gross_earnings: int
    deductions: dict[str, int]  # pf, esi, professional_tax, tds
    total_deductions: int
    employer_contributions: dict[str, int]  # pf, esi
    net_pay: int
    tax_projection: dict[str, int]  # projected_annual_gross, taxable_income, annual_tax, tds_paid_before, months_remaining
    warnings: list[str] = Field(default_factory=list)


class PayrollRunRead(BaseModel):
    id: str
    month: str
    status: RunStatus
    employee_count: int
    totals: dict[str, int]  # gross, deductions, net_pay, employer_cost, pf, esi, professional_tax, tds
    warnings: list[str]
    skipped: list[str]  # people employed in the month who were not paid, with the reason
    created_at: datetime
    calculated_at: datetime
    finalized_at: datetime | None = None
    finalized_by: str | None = None  # email


class PayrollRunDetail(PayrollRunRead):
    payslips: list[PayslipRead]


class PayrollRunPage(BaseModel):
    items: list[PayrollRunRead]
    total: int
    page: int
    page_size: int


class PayslipPage(BaseModel):
    items: list[PayslipRead]
    total: int
    page: int
    page_size: int


class PayrollRunCreate(BaseModel):
    month: str = Field(pattern=r"^(19|20)\d{2}-(0[1-9]|1[0-2])$")


class PayrollFinalize(BaseModel):
    acknowledge_warnings: bool = False
