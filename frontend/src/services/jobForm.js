// Job posting fields as form values and back. Shared by the Recruitment page (Edit details) and the HR assistant's
// job draft card, so both send the same shapes.

// ISO instant -> value for <input type="datetime-local"> in the browser's time (the reverse of jobBody's toISOString()).
export function localDateTime(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export function formFromJob(job) {
  return {
    department: job.department || "",
    description: job.description || "",
    responsibilities: (job.responsibilities || []).join("\n"),
    required_skills: (job.required_skills || []).join(", "),
    preferred_skills: (job.preferred_skills || []).join(", "),
    minimum_experience: job.minimum_experience ?? "",
    openings: job.openings ?? 1,
    deadline: localDateTime(job.deadline)
  };
}

export function jobBody(title, details) {
  const list = (value, separator) => String(value).split(separator).map(item => item.trim()).filter(Boolean);
  return {
    title: title.trim(),
    department: details.department.trim() || null,
    description: details.description.trim() || null,
    responsibilities: list(details.responsibilities, "\n"),
    required_skills: list(details.required_skills, ","),
    preferred_skills: list(details.preferred_skills, ","),
    minimum_experience: details.minimum_experience === "" ? null : Number(details.minimum_experience),
    openings: Math.max(1, Math.round(Number(details.openings ?? 1) || 1)),
    deadline: details.deadline ? new Date(details.deadline).toISOString() : null
  };
}

/** Only the fields that differ between two jobBody() results (PATCH is partial). */
export function changedFields(before, after) {
  return Object.fromEntries(Object.entries(after).filter(([key, value]) => JSON.stringify(value) !== JSON.stringify(before[key])));
}
