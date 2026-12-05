export const EMPLOYMENT_TYPES = [
  ["full_time", "Full-time"],
  ["part_time", "Part-time"],
  ["contract", "Contract"],
  ["intern", "Intern"]
];

export const EMPLOYEE_STATUSES = [
  ["active", "Active"],
  ["on_notice", "On notice"],
  ["exited", "Exited"]
];

export function label(options, value) {
  return options.find(([key]) => key === value)?.[1] || value || "—";
}

export function formatDate(value) {
  if (!value) return "—";
  // Dates are plain YYYY-MM-DD; parse as local midnight so the day never shifts across time zones.
  const [year, month, day] = String(value).slice(0, 10).split("-").map(Number);
  return new Date(year, month - 1, day).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

export function formatMoney(compensation) {
  if (!compensation) return "—";
  return new Intl.NumberFormat(undefined, { style: "currency", currency: compensation.currency, maximumFractionDigits: 0 }).format(compensation.annual_ctc);
}

/** Turn an empty form value into null so the API clears the field instead of storing "". */
export function blankToNull(value) {
  return value === "" || value === undefined ? null : value;
}
