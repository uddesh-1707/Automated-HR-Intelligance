import { formatDate } from "./employeeOptions";

export const LEAVE_STATUSES = [
  ["pending", "Pending"],
  ["approved", "Approved"],
  ["rejected", "Rejected"],
  ["cancelled", "Cancelled"]
];

export const HALF_DAYS = { first_half: "First half", second_half: "Second half" };

export function leaveStatusLabel(status) {
  return LEAVE_STATUSES.find(([key]) => key === status)?.[1] || status;
}

export function formatLeaveDates(request) {
  if (request.start_date === request.end_date) {
    return `${formatDate(request.start_date)}${request.half_day ? ` · ${HALF_DAYS[request.half_day]}` : ""}`;
  }
  return `${formatDate(request.start_date)} – ${formatDate(request.end_date)}`;
}

export function formatDayCount(days) {
  return `${Number.isInteger(days) ? days : days.toFixed(1)} day${days === 1 ? "" : "s"}`;
}

export function formatBalance(value) {
  if (value === null || value === undefined) return "No limit";
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

export const APPROVAL_LEVELS = { manager: "Reporting manager", skip_manager: "Skip-level manager", hr: "HR" };

// Chains an administrator can pick for a leave type. Levels always run in this order.
export const APPROVAL_CHAINS = [
  ["manager"],
  ["manager", "skip_manager"],
  ["manager", "hr"],
  ["manager", "skip_manager", "hr"],
  ["hr"]
];

export function chainLabel(chain = ["manager"]) {
  return chain.map(level => APPROVAL_LEVELS[level] || level).join(" → ");
}

export const DECIDE_AS_TEXT = {
  approver: "",
  hr: "As HR",
  delegate: "On behalf of",
  override: "HR override"
};
