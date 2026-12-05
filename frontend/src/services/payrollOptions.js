export { downloadFile } from "./download";

const RUPEES = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });

/** 123456 -> "₹1,23,456" (Indian grouping). */
export function rupees(value) {
  return value === null || value === undefined ? "—" : RUPEES.format(value);
}

/** "2026-11" -> "November 2026" */
export function monthLabel(month) {
  const [year, number] = month.split("-").map(Number);
  return new Date(Date.UTC(year, number - 1, 1)).toLocaleString("en-IN", { month: "long", year: "numeric", timeZone: "UTC" });
}

/** The month before the given IST date ("2026-12-04" -> "2026-11"): payroll is normally run for the month just ended. */
export function previousMonth(isoDate) {
  const [year, month] = isoDate.split("-").map(Number);
  return month === 1 ? `${year - 1}-12` : `${year}-${String(month - 1).padStart(2, "0")}`;
}

export function formatDays(value) {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

export const TAX_REGIMES = [["new", "New regime"], ["old", "Old regime"]];

export function payslipFilename(slip) {
  return `payslip-${slip.employee_code}-${slip.month}.pdf`;
}
