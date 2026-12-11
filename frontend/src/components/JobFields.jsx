/**
 * The inputs of a job posting, as form values from services/jobForm.js. Used by the Recruitment page's Edit details and
 * the HR assistant's job draft card. `suggested` marks fields the assistant drafted, so HR knows what to check.
 */
export default function JobFields({ title, onTitle, details, onDetails, suggested = [] }) {
  const set = key => event => onDetails({ ...details, [key]: event.target.value });
  const mark = (...keys) => keys.some(key => suggested.includes(key)) ? <small className="job-suggested">Suggested</small> : null;
  return (
    <div className="job-form-grid">
      <label>Job title<input required aria-label="Job title" minLength="2" maxLength="180" value={title} onChange={event => onTitle(event.target.value)} placeholder="e.g. Backend Developer" /></label>
      <label>Department or team {mark("department")}<input aria-label="Department or team" maxLength="120" value={details.department} onChange={set("department")} placeholder="Engineering" /></label>
      <label className="job-form-wide">Description {mark("description")}<textarea aria-label="Description" rows="4" maxLength="10000" value={details.description} onChange={set("description")} placeholder="Describe the role and what success looks like" /></label>
      <label className="job-form-wide">Responsibilities <small>One per line</small> {mark("responsibilities")}<textarea aria-label="Responsibilities" rows="4" value={details.responsibilities} onChange={set("responsibilities")} placeholder={"Build reliable services\nCollaborate across teams"} /></label>
      <label>Required skills <small>Comma-separated</small> {mark("required_skills")}<input aria-label="Required skills" value={details.required_skills} onChange={set("required_skills")} placeholder="Python, distributed systems" /></label>
      <label>Preferred skills <small>Comma-separated</small> {mark("preferred_skills")}<input aria-label="Preferred skills" value={details.preferred_skills} onChange={set("preferred_skills")} placeholder="AWS, Kubernetes" /></label>
      <label>Minimum experience (years) {mark("minimum_experience")}<input aria-label="Minimum experience" type="number" min="0" max="80" step="0.5" value={details.minimum_experience} onChange={set("minimum_experience")} /></label>
      <label>Openings <small>People to hire</small><input aria-label="Openings" type="number" min="1" max="1000" step="1" value={details.openings ?? 1} onChange={set("openings")} /></label>
      <label>Application deadline {mark("deadline")}<input aria-label="Application deadline" type="datetime-local" value={details.deadline} onChange={set("deadline")} /></label>
    </div>
  );
}
