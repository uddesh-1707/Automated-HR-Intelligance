"""Load demo attendance for the sample employees (emails ending @example.com) plus India's national holidays.

Run from the backend folder after seed_employees:  python -m scripts.seed_attendance
Covers the first day of last month up to yesterday (IST). Existing records are never changed, so it is safe
to run repeatedly. The same pseudo-random pattern is produced every time (fixed seed). Never run against production data.
"""

import random
from datetime import date, datetime, timedelta, timezone

from app.core.database import database
from app.models import ATTENDANCE, EMPLOYEES, HOLIDAYS, create_indexes, new_id
from app.services.attendance import IST, get_settings, today_ist

NATIONAL_HOLIDAYS = [  # the three gazetted national holidays; add state and festival holidays from the HR screen
    ("01-26", "Republic Day"),
    ("08-15", "Independence Day"),
    ("10-02", "Gandhi Jayanti"),
]


def _at(day: date, minutes_after_midnight: int) -> datetime:
    local = datetime(day.year, day.month, day.day, tzinfo=IST) + timedelta(minutes=minutes_after_midnight)
    return local.astimezone(timezone.utc)


def main() -> None:
    create_indexes(database)
    today = today_ist()
    for year in (today.year, today.year + 1):
        for month_day, name in NATIONAL_HOLIDAYS:
            database[HOLIDAYS].update_one(
                {"date": f"{year}-{month_day}"},
                {"$setOnInsert": {"_id": new_id(), "name": name, "created_by": "seed-script", "created_at": datetime.now(timezone.utc)}},
                upsert=True,
            )

    settings = get_settings(database)
    holidays = {row["date"] for row in database[HOLIDAYS].find({}, {"date": 1})}
    start = (today.replace(day=1) - timedelta(days=1)).replace(day=1)  # first day of last month
    employees = list(database[EMPLOYEES].find({"email": {"$regex": r"@example\.com$"}, "status": {"$in": ["active", "on_notice"]}}))
    rng = random.Random(20261204)
    created = 0
    day = start
    while day < today:
        iso = day.isoformat()
        if day.weekday() in settings.working_days and iso not in holidays:
            for employee in employees:
                if iso < employee["date_of_joining"]:
                    continue
                roll = rng.random()
                if roll < 0.04:
                    continue  # absent: no record at all
                arrive = rng.randint(8 * 60 + 45, 9 * 60 + 28) if roll < 0.82 else rng.randint(9 * 60 + 31, 10 * 60 + 30)
                if roll > 0.96:
                    leave = None  # forgot to check out
                elif roll > 0.90:
                    leave = arrive + rng.randint(4 * 60 + 10, 6 * 60)  # half day
                else:
                    leave = arrive + rng.randint(8 * 60 + 5, 9 * 60 + 40)
                result = database[ATTENDANCE].update_one(
                    {"employee_id": employee["_id"], "date": iso},
                    {"$setOnInsert": {
                        "_id": new_id(), "check_in": _at(day, arrive), "check_out": _at(day, leave) if leave else None,
                        "source": "seed", "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc),
                    }},
                    upsert=True,
                )
                created += 1 if result.upserted_id else 0
        day += timedelta(days=1)
    print(f"Holidays ensured for {today.year}-{today.year + 1}. Attendance records created: {created} "
          f"for {len(employees)} sample employees from {start.isoformat()} to {(today - timedelta(days=1)).isoformat()}.")


if __name__ == "__main__":
    main()
