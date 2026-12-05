export const DAY_STATUS = {
  present: { label: "Present", short: "P" },
  half_day: { label: "Half day", short: "½" },
  absent: { label: "Absent", short: "A" },
  checked_in: { label: "Checked in", short: "In" },
  incomplete: { label: "No check-out", short: "?" },
  not_checked_in: { label: "Not checked in", short: "–" },
  weekly_off: { label: "Weekly off", short: "Off" },
  holiday: { label: "Holiday", short: "H" },
  upcoming: { label: "Upcoming", short: "" },
  not_employed: { label: "Not employed", short: "" },
  on_leave: { label: "On leave", short: "L" },
  half_day_leave: { label: "Half-day leave", short: "½L" },
  relieved: { label: "Relieved (paid notice)", short: "N" }
};

export const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export function statusLabel(status) {
  return DAY_STATUS[status]?.label || status;
}

export function formatMinutes(minutes) {
  if (minutes === null || minutes === undefined) return "—";
  return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m`;
}

/** Current date and month in India Standard Time, whatever the browser's own time zone is. */
export function todayIst() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date()); // YYYY-MM-DD
}

export function currentMonthIst() {
  return todayIst().slice(0, 7);
}

export function shiftMonth(month, delta) {
  const [year, number] = month.split("-").map(Number);
  const moved = new Date(year, number - 1 + delta, 1);
  return `${moved.getFullYear()}-${String(moved.getMonth() + 1).padStart(2, "0")}`;
}

export function monthTitle(month) {
  const [year, number] = month.split("-").map(Number);
  return new Date(year, number - 1, 1).toLocaleDateString(undefined, { month: "long", year: "numeric" });
}

export function formatDays(value) {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}
