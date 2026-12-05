import { formatDate } from "./employeeOptions";

export const DOCUMENT_STATUSES = [
  ["pending", "Waiting for verification"],
  ["verified", "Verified"],
  ["rejected", "Rejected"],
  ["superseded", "Replaced"],
  ["archived", "Archived"]
];

export const POLICY_CATEGORIES = [["policy", "Policy"], ["handbook", "Handbook"], ["form", "Form"], ["other", "Other"]];

export const ACCEPTED_FILES = ".pdf,.png,.jpg,.jpeg,.docx";

export function statusLabel(status) {
  return DOCUMENT_STATUSES.find(([key]) => key === status)?.[1] || status;
}

export function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** "Expired", "Expires in 12 days" or the date, relative to today's IST date (YYYY-MM-DD). */
export function expiryText(expiresOn, today) {
  if (!expiresOn) return "—";
  const days = Math.round((Date.parse(`${expiresOn}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 86400000);
  if (days < 0) return `Expired ${formatDate(expiresOn)}`;
  if (days <= 30) return `Expires in ${days} day${days === 1 ? "" : "s"}`;
  return formatDate(expiresOn);
}

export function isExpiringSoon(expiresOn, today) {
  if (!expiresOn) return false;
  return Date.parse(`${expiresOn}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`) <= 30 * 86400000;
}

/** Build the multipart body for an upload; empty optional fields are left out. */
export function uploadBody(fields, file) {
  const body = new FormData();
  for (const [key, value] of Object.entries(fields)) {
    if (value !== "" && value !== null && value !== undefined) body.append(key, value);
  }
  body.append("file", file);
  return body;
}
