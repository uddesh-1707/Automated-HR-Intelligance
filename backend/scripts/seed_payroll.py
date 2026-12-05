"""Give the sample employees (emails ending @example.com) demo payroll details. Safe to run repeatedly.

Run from the backend folder after seed_employees:  python -m scripts.seed_payroll
Only employees without payroll details are touched. PAN, UAN and bank numbers are made-up demo values in the right
format. The company name is set only while it is still the default. Never run against production data.
"""

from datetime import datetime, timezone

from app.core.database import database
from app.models import EMPLOYEES, SETTINGS, create_indexes
from app.schemas.payroll import PayrollProfile
from app.services.payroll import get_settings

STATE_BY_CITY = {"Bengaluru": "KA", "Hyderabad": "TS", "Mumbai": "MH", "Pune": "MH", "Delhi": "DL", "Kolkata": "WB", "Ahmedabad": "GJ"}
OLD_REGIME = {"priya.menon@example.com": 200000, "rahul.verma@example.com": 250000}  # two people who declared 80C/80D/HRA-style deductions


def main() -> None:
    create_indexes(database)
    if get_settings(database).company_name == "Company name not set":
        database[SETTINGS].update_one(
            {"_id": "payroll"},
            {"$set": {"company_name": "PeopleFlow Demo Pvt. Ltd.", "company_address": "Demo address, Bengaluru 560001"}},
            upsert=True,
        )
    updated = 0
    employees = database[EMPLOYEES].find({"email": {"$regex": r"@example\.com$"}, "payroll": {"$exists": False}}).sort("employee_code", 1)
    for employee in employees:
        number = int(employee["employee_code"].split("-")[1])
        profile = PayrollProfile(
            tax_regime="old" if employee["email"] in OLD_REGIME else "new",
            old_regime_deductions=OLD_REGIME.get(employee["email"], 0),
            pt_state=STATE_BY_CITY.get(employee.get("work_location") or ""),
            pf_applicable=employee.get("employment_type") != "intern",
            pan=f"DEMOP{number:04d}X",
            uan=f"1000{number:08d}",
            bank_account=f"50100{number:07d}",
            ifsc="HDFC0001234",
        )
        database[EMPLOYEES].update_one({"_id": employee["_id"]}, {"$set": {"payroll": profile.model_dump(), "updated_at": datetime.now(timezone.utc)}})
        updated += 1
    print(f"Payroll details added for {updated} sample employee(s).")


if __name__ == "__main__":
    main()
