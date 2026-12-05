"""Load sample departments and 15 employees for local demos. Safe to run repeatedly (existing emails are skipped).

Run from the backend folder:  python -m scripts.seed_employees
Uses MONGODB_URI / MONGODB_DATABASE from the repository-root .env. Never run against production data.
"""

from fastapi import HTTPException

from app.core.database import database
from app.models import DEPARTMENTS, EMPLOYEES, create_indexes
from app.schemas.employees import DepartmentWrite, EmployeeCreate
from app.services import employees as service

SEED_USER = {"_id": "seed-script", "role": "admin"}
DEPARTMENTS_DATA = [
    ("Engineering", "Builds and runs the product."),
    ("Product", "Product management and design."),
    ("Human Resources", "People operations, hiring and policy."),
    ("Sales", "New business and account management."),
    ("Finance", "Accounting, payroll and compliance."),
]
# (name, email local part, department, designation, manager email or None, type, location, joined, annual CTC in INR)
EMPLOYEES_DATA = [
    ("Meera Iyer", "meera.iyer", "Engineering", "VP Engineering", None, "full_time", "Bengaluru", "2019-04-01", 4800000),
    ("Arjun Nair", "arjun.nair", "Engineering", "Senior Backend Engineer", "meera.iyer", "full_time", "Bengaluru", "2021-07-12", 2600000),
    ("Kavya Reddy", "kavya.reddy", "Engineering", "Frontend Engineer", "meera.iyer", "full_time", "Hyderabad", "2022-02-01", 1800000),
    ("Rohan Gupta", "rohan.gupta", "Engineering", "DevOps Engineer", "meera.iyer", "full_time", "Remote", "2023-01-09", 2000000),
    ("Sneha Patil", "sneha.patil", "Engineering", "Software Engineering Intern", "arjun.nair", "intern", "Pune", "2025-06-02", 480000),
    ("Vikram Shah", "vikram.shah", "Product", "Head of Product", None, "full_time", "Mumbai", "2020-03-16", 4000000),
    ("Ananya Das", "ananya.das", "Product", "Product Designer", "vikram.shah", "full_time", "Mumbai", "2022-09-19", 1700000),
    ("Priya Menon", "priya.menon", "Human Resources", "HR Manager", None, "full_time", "Bengaluru", "2020-11-02", 2200000),
    ("Imran Khan", "imran.khan", "Human Resources", "Talent Acquisition Specialist", "priya.menon", "full_time", "Bengaluru", "2023-05-15", 1100000),
    ("Neha Joshi", "neha.joshi", "Human Resources", "HR Generalist", "priya.menon", "part_time", "Pune", "2024-08-01", 600000),
    ("Rahul Verma", "rahul.verma", "Sales", "Sales Director", None, "full_time", "Delhi", "2019-10-07", 4200000),
    ("Divya Singh", "divya.singh", "Sales", "Account Executive", "rahul.verma", "full_time", "Delhi", "2023-03-20", 1300000),
    ("Karan Malhotra", "karan.malhotra", "Sales", "Sales Consultant", "rahul.verma", "contract", "Remote", "2024-12-02", 900000),
    ("Lakshmi Pillai", "lakshmi.pillai", "Finance", "Finance Manager", None, "full_time", "Chennai", "2021-01-11", 2500000),
    ("Aditya Kulkarni", "aditya.kulkarni", "Finance", "Payroll Analyst", "lakshmi.pillai", "full_time", "Chennai", "2024-02-26", 1000000),
]


def main() -> None:
    create_indexes(database)
    department_ids = {}
    for name, description in DEPARTMENTS_DATA:
        existing = database[DEPARTMENTS].find_one({"name_normalized": name.casefold()})
        department_ids[name] = existing["_id"] if existing else service.create_department(
            database, DepartmentWrite(name=name, description=description), SEED_USER
        ).id
    created = skipped = 0
    for name, local, department, designation, manager, kind, location, joined, ctc in EMPLOYEES_DATA:
        email = f"{local}@example.com"
        if database[EMPLOYEES].find_one({"email": email}, {"_id": 1}):
            skipped += 1
            continue
        manager_doc = database[EMPLOYEES].find_one({"email": f"{manager}@example.com"}, {"_id": 1}) if manager else None
        try:
            service.create_employee(database, EmployeeCreate(
                full_name=name, email=email, department_id=department_ids[department], designation=designation,
                manager_id=manager_doc["_id"] if manager_doc else None, employment_type=kind, work_location=location,
                date_of_joining=joined, phone="+91 98765 4" + str(10000 + created)[1:],
                compensation={"annual_ctc": ctc, "currency": "INR"},
            ), SEED_USER)
            created += 1
        except HTTPException as exc:
            print(f"Skipped {email}: {exc.detail}")
    print(f"Departments: {len(department_ids)}. Employees created: {created}, already present: {skipped}.")


if __name__ == "__main__":
    main()
