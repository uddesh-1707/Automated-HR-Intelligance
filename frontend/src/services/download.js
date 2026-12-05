import { apiRequest } from "./api";

/** Fetch a file through the authenticated API and hand it to the browser as a download. */
export async function downloadFile(path, filename) {
  const blob = await apiRequest(path, { responseType: "blob" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
