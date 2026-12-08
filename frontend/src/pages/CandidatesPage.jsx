import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { apiRequest } from "../services/api";
import { EmptyState, ErrorMessage, StageBadge } from "../components/Feedback";
import { useToast } from "../components/Toast";
import { useDataRefresh } from "../services/events";
import JobFields from "../components/JobFields";
import { changedFields, formFromJob, jobBody } from "../services/jobForm";

const PAGE_SIZE = 25;
export default function CandidatesPage() {
  const [items, setItems] = useState([]);
  const [jobs, setJobs] = useState([]);
  const [search, setSearchValue] = useState("");
  const [stage, setStageValue] = useState("");
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  // A new search or filter starts again from the first page.
  const setSearch = value => { setSearchValue(value); setPage(1); };
  const setStage = value => { setStageValue(value); setPage(1); };
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const toast = useToast();
  const [loading, setLoading] = useState(true);
  // New jobs are drafted by the HR assistant; the form here only edits an existing job (null: no form).
  const [editingJob, setEditingJob] = useState(null);
  const [jobTitle, setJobTitle] = useState("");
  const [jobDetails, setJobDetails] = useState(null);
  const [saving, setSaving] = useState(false);
  const formRef = useRef(null);
  const [shortlist, setShortlist] = useState(null);
  const load = useCallback(() => {
    setLoading(true);
    setError("");
    const params = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) });
    if (search.trim()) params.set("search", search.trim());
    if (stage) params.set("stage", stage);
    Promise.all([apiRequest(`/recruitment/applications?${params}`), apiRequest("/recruitment/jobs")])
      .then(([applications, activeJobs]) => {
        setItems(applications.items);
        setTotal(applications.total);
        setJobs(activeJobs);
      })
      .catch(err => setError(err.message))
      .finally(() => setLoading(false));
  }, [search, stage, page]);
  useEffect(() => { load(); }, [load]);
  useDataRefresh(() => load(), { interval: 0 });
  function closeEditor() {
    setEditingJob(null);
    setJobTitle("");
    setJobDetails(null);
  }
  function startEdit(job) {
    setEditingJob(job);
    setJobTitle(job.title);
    setJobDetails(formFromJob(job));
    setError("");
    formRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
  }
  async function saveJob(event) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      // PATCH is partial: send only the fields that differ from the job as it was loaded.
      const changes = changedFields(jobBody(editingJob.title, formFromJob(editingJob)), jobBody(jobTitle, jobDetails));
      if (Object.keys(changes).length) {
        const updated = await apiRequest(`/recruitment/jobs/${editingJob.id}`, { method: "PATCH", body: changes });
        setJobs(current => current.map(item => item.id === updated.id ? { ...item, ...updated } : item));
        toast.success(`"${updated.title}" updated.`);
      } else {
        toast.info("Nothing changed.");
      }
      closeEditor();
    } catch (err) {
      setError(err.message);
      toast.error(err.message);
    } finally {
      setSaving(false);
    }
  }
  async function changeJobStatus(job, action) {
    setError("");
    try {
      const updated = await apiRequest(`/recruitment/jobs/${job.id}/${action}`, { method: "POST" });
      setJobs(current => current.map(item => item.id === updated.id ? updated : item));
      toast.success({ publish: `"${job.title}" is published and accepting applications.`, close: `Applications for "${job.title}" are closed.`, archive: `"${job.title}" was archived.` }[action] || "Job updated.");
    } catch (err) {
      setError(err.message);
      toast.error(err.message);
    }
  }
  async function deleteJob(job) {
    const count = job.application_count || 0;
    const warning = count
      ? `Delete "${job.title}" and its ${count} application${count === 1 ? "" : "s"}? Resumes, interviews and drafts for those candidates will be removed and any scheduled calendar events cancelled. This cannot be undone.`
      : `Delete "${job.title}"? Its public application form will stop working. This cannot be undone.`;
    if (!window.confirm(warning)) return;
    setError("");
    setNotice("");
    try {
      const result = await apiRequest(`/recruitment/jobs/${job.id}?delete_applications=${count > 0}`, { method: "DELETE" });
      setJobs(current => current.filter(item => item.id !== job.id));
      setNotice(`Deleted "${job.title}"${result?.deleted_applications ? ` and ${result.deleted_applications} application${result.deleted_applications === 1 ? "" : "s"}` : ""}.`);
      toast.success(`Deleted "${job.title}".`);
      load();
    } catch (err) {
      setError(err.message);
      toast.error(err.message);
    }
  }
  async function openShortlist(job) {
    setShortlist({ job, limit: job.shortlist_limit || 10, busy: false, result: null });
    try {
      const saved = await apiRequest(`/recruitment/jobs/${job.id}/shortlist`);
      setShortlist(current => current && current.job.id === job.id ? { ...current, limit: saved.limit || current.limit, result: saved.results.length ? saved : null } : current);
    } catch { /* no saved ranking yet */ }
  }
  async function runShortlist(apply) {
    const { job, limit } = shortlist;
    if (apply && !window.confirm(`Move the top ${limit} eligible candidates for "${job.title}" from Needs review to Screening? Nobody is rejected.`)) return;
    setShortlist(current => ({ ...current, busy: true }));
    setError("");
    try {
      const result = await apiRequest(`/recruitment/jobs/${job.id}/shortlist`, { method: "POST", body: { limit: Number(limit), apply } });
      setShortlist(current => ({ ...current, busy: false, result }));
      toast.success(`Shortlisting finished: ${result.counts.shortlisted || 0} shortlisted, ${result.counts.needs_review || 0} need review${apply ? `, ${result.moved_to_screening} moved to Screening` : ""}.`);
      load();
    } catch (err) {
      setShortlist(current => ({ ...current, busy: false }));
      setError(err.message);
      toast.error(err.message);
    }
  }
  async function copyLink(value) {
    try {
      await navigator.clipboard.writeText(`${window.location.origin}/apply/${value}`);
      toast.success("Application link copied to the clipboard.");
    } catch {
      setError("Could not copy the link automatically. Open the public URL directly.");
    }
  }
  return (
    <div>
      <div className="page-heading"><div><div className="eyebrow">HIRING</div><h1>Recruitment</h1><p className="muted">Job postings, applications and resume shortlisting.</p></div><Link className="button button-primary" to="/google-forms">Application intake <span>↗</span></Link></div>
      <ErrorMessage>{error}</ErrorMessage>
      {notice && <div className="alert alert-success" role="status">{notice}</div>}
      <section className="panel job-create-panel" ref={formRef}>
        {editingJob ? <>
          <div className="job-create-intro"><div className="metric-icon green">✎</div><div><h3>Edit “{editingJob.title}”</h3><p>{editingJob.status === "published" ? "Changes show on the public application form straight away." : "Add a description or responsibilities before publishing."}</p></div></div>
          <form className="job-create-form job-create-expanded" onSubmit={saveJob} aria-label="Edit job">
            <JobFields title={jobTitle} onTitle={setJobTitle} details={jobDetails} onDetails={setJobDetails} />
            <div className="job-form-actions">
              <button type="button" className="button button-quiet" onClick={closeEditor} disabled={saving}>Cancel</button>
              <button className="button button-dark" disabled={saving}>{saving ? "Saving…" : "Save changes"}</button>
            </div>
          </form>
        </> : <div className="job-create-intro job-create-assistant">
          <div className="metric-icon green">✦</div>
          <div><h3>New job posting</h3><p>Ask the HR assistant, for example “Create a job for Data Analyst with 2-4 years, skills: SQL, Power BI”. It drafts the description, responsibilities, skills, experience and deadline for you to accept, edit or reject.</p></div>
          <Link className="button button-primary" to="/assistant">Open HR assistant</Link>
        </div>}
      </section>
      {jobs.length > 0 && <section className="jobs-overview"><div className="panel-heading"><div><div className="eyebrow">OPENINGS</div><h2>Job postings <span className="count-pill">{jobs.length}</span></h2></div></div><div className="job-cards">{jobs.map(job => <article className="panel job-card" key={job.id}><div className="job-card-heading"><div><h3>{job.title}</h3><p>{job.department || "Team not specified"} · {job.application_count} application{job.application_count === 1 ? "" : "s"}</p></div><span className={`badge job-status-${job.status}`}>{job.status}</span></div>{job.deadline && <div className="job-deadline">Deadline · {new Date(job.deadline).toLocaleString(undefined, { timeZone: job.timezone })}</div>}{job.public_url && <div className="job-public-link"><a href={`${window.location.origin}/apply/${job.public_url.split("/").pop()}`} target="_blank" rel="noreferrer">Open public form ↗</a><button className="button button-quiet button-small" onClick={() => copyLink(job.public_url.split("/").pop())}>Copy link</button></div>}<div className="job-card-actions">{job.status === "draft" && <button className="button button-primary button-small" onClick={() => changeJobStatus(job, "publish")}>Publish role</button>}{job.status === "published" && <button className="button button-quiet button-small" onClick={() => changeJobStatus(job, "close")}>Close applications</button>}{job.status === "closed" && <button className="button button-quiet button-small" onClick={() => changeJobStatus(job, "archive")}>Archive</button>}{(job.status === "draft" || job.status === "published") && <button className="button button-quiet button-small" onClick={() => startEdit(job)}>Edit details</button>}<button className="button button-quiet button-small" onClick={() => { setStage(""); setSearch(job.title); }}>View applicants</button><button className="button button-quiet button-small" onClick={() => openShortlist(job)} disabled={!job.application_count} title={job.application_count ? undefined : "No applications to shortlist yet"}>Shortlist resumes</button><button className="button button-quiet button-small danger-text" onClick={() => deleteJob(job)}>Delete form</button></div></article>)}</div></section>}
      {shortlist && <section className="panel shortlist-panel" aria-label="Resume shortlisting">
        <div className="panel-heading"><div><div className="eyebrow">EXPLAINABLE RESUME SHORTLISTING</div><h2>{shortlist.job.title}</h2><p className="muted">Resumes are compared with the job description, required and preferred skills and responsibilities, using synonyms, semantic similarity and an optional LLM check. Missing evidence is never treated as proof of a missing skill.</p></div><button className="button button-quiet button-small" onClick={() => setShortlist(null)}>Close</button></div>
        <div className="shortlist-controls"><label>Shortlist size<input type="number" min="1" max="500" value={shortlist.limit} onChange={event => setShortlist({ ...shortlist, limit: event.target.value })} /></label><button className="button button-primary" disabled={shortlist.busy} onClick={() => runShortlist(false)}>{shortlist.busy ? "Assessing resumes…" : "Run shortlisting"}</button><button className="button button-quiet" disabled={shortlist.busy} onClick={() => runShortlist(true)}>Run and move shortlisted to Screening</button></div>
        {shortlist.result?.results?.length ? shortlist.result.results.map(row => <article className="shortlist-row" key={row.application_id}><div className="shortlist-rank">{row.rank ? `#${row.rank}` : "—"}</div><div><Link className="text-link" to={`/recruitment/${row.application_id}`}><b>{row.candidate_name}</b></Link><p>{row.explanation}</p><div>{row.required_skills?.map(skill => <span key={skill.requirement} className={`evidence-chip evidence-${skill.status}`} title={skill.evidence || "No evidence found in the resume"}>{skill.requirement}: {skill.status.replaceAll("_", " ")}</span>)}</div></div><div><span className={`badge status-${row.status}`}>{row.status.replaceAll("_", " ")}</span><p>{row.score == null ? "" : `${row.score}/100`}</p></div></article>) : <p className="muted">{shortlist.busy ? "" : "No shortlisting has been run for this job yet."}</p>}
      </section>}
      <section className="panel list-panel"><div className="list-toolbar"><div><h2>Applications <span className="count-pill">{total}</span></h2><p className="muted">Review people across your hiring pipeline.</p></div><div className="filters"><form className="search-box" onSubmit={e => e.preventDefault()}><span>⌕</span><input aria-label="Search applications" placeholder="Search name, email or role" value={search} onChange={e => setSearch(e.target.value)} /></form><select aria-label="Filter stage" value={stage} onChange={e => setStage(e.target.value)}><option value="">All stages</option><option value="needs_review">Needs review</option><option value="screening">Screening</option><option value="interview">Interview</option><option value="offer">Offer</option><option value="hired">Hired</option><option value="rejected">Rejected</option></select></div></div>
        {loading ? <div className="loading-row"><span className="spinner" />Loading candidates…</div> : items.length === 0 ? <EmptyState title="No applications yet">Applications submitted through your form will appear here. Create an open role to get started.</EmptyState> : <div className="table-wrap"><table><thead><tr><th>Candidate</th><th>Role</th><th>Experience</th><th>Applied</th><th>ATS assistance</th><th>Stage</th><th></th></tr></thead><tbody>{items.map(item => <tr key={item.id}><td><Link className="candidate-cell" to={`/recruitment/${item.id}`}><span className="avatar avatar-table">{item.candidate.name[0]?.toUpperCase()}</span><span><b>{item.candidate.name}</b><small>{item.candidate.email}</small></span></Link></td><td>{item.job.title}</td><td>{item.candidate.experience_years == null ? "—" : `${item.candidate.experience_years} yrs`}</td><td>{new Date(item.applied_at).toLocaleDateString()}</td><td>{item.ats_score == null ? <span className="badge status-pending">{item.matching_status}</span> : <b className="ats-table-score">{item.ats_score}/100</b>}</td><td><StageBadge stage={item.stage} />{item.pipeline_status && <small className="pipeline-chip pipeline-chip-table">{item.pipeline_status}</small>}</td><td><Link className="row-link" aria-label={`Review ${item.candidate.name}`} to={`/recruitment/${item.id}`}>→</Link></td></tr>)}</tbody></table></div>}
        {total > PAGE_SIZE && (
          <div className="pagination">
            <button className="button button-quiet button-small" disabled={page <= 1} onClick={() => setPage(page - 1)}>← Previous</button>
            <span>Page {page} of {Math.ceil(total / PAGE_SIZE)}</span>
            <button className="button button-quiet button-small" disabled={page >= Math.ceil(total / PAGE_SIZE)} onClick={() => setPage(page + 1)}>Next →</button>
          </div>
        )}
      </section>

      {jobs.length > 0 && <p className="subtle-foot">{jobs.length} active role{jobs.length === 1 ? "" : "s"} · job titles are matched exactly by the intake form</p>}
    </div>
  );
}
