import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiRequest } from "../services/api";
import { ErrorMessage, StageBadge } from "./Feedback";
import { useToast } from "./Toast";

/**
 * Automatic screening: every application is matched with the job description when it arrives. The match and the
 * recommendation come from the evidence in the resume; HR accepts a recommendation (or a job's rule moves strong
 * matches to Screening). Nobody is rejected without HR.
 */
const LABELS = { shortlist: "Shortlist", review: "Review", not_a_fit: "Not a fit" };
const HEADLINES = { shortlist: "Recommended: shortlist", review: "Recommended: HR review", not_a_fit: "Recommended: not a fit" };
const ACCEPT_TARGET = { shortlist: "screening", not_a_fit: "rejected" };

export function RecommendationBadge({ value }) {
  return <span className={`badge rec-${value || "pending"}`}>{LABELS[value] || "Not screened"}</span>;
}

function canAccept(stage, recommendation) {
  return stage === "needs_review" && Boolean(ACCEPT_TARGET[recommendation]);
}

/** The candidate page: match, recommendation, summary, strengths, gaps and interview questions. */
export function ScreeningSummary({ application, onUpdated }) {
  const toast = useToast();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const screening = application.screening;

  async function run(kind, work, message) {
    setBusy(kind);
    setError("");
    try {
      await work();
      onUpdated(await apiRequest(`/recruitment/applications/${application.id}`));
      toast.success(message);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy("");
    }
  }
  const rescreen = () => run("screen", () => apiRequest(`/recruitment/applications/${application.id}/screen`, { method: "POST" }),
    "Screened again against the job as it is now.");
  function accept() {
    const reject = screening.recommendation === "not_a_fit";
    if (reject && !window.confirm(`Reject ${application.candidate.name}'s application?`)) return;
    run("accept", () => apiRequest(`/recruitment/jobs/${application.job.id}/screening/accept`, { method: "POST", body: { application_ids: [application.id], expected: { [application.id]: screening.recommendation } } }),
      reject ? "Application rejected." : "Moved to Screening.");
  }

  const heading = <div><div className="eyebrow">AUTOMATIC SCREENING · YOU DECIDE</div><h2>Match with the job description</h2></div>;
  if (!screening) {
    return (
      <section className="panel screening-panel" aria-label="Screening">
        <div className="panel-heading">{heading}<button className="button button-quiet button-small" disabled={Boolean(busy)} onClick={rescreen}>{busy ? "Screening…" : "Screen now"}</button></div>
        <ErrorMessage>{error}</ErrorMessage>
        <p className="muted">{application.processing_status === "failed" && application.processing_error
          ? `Not screened: ${application.processing_error}`
          : "This resume hasn't been screened yet. It happens automatically a few seconds after the application arrives."}</p>
      </section>
    );
  }
  return (
    <section className="panel screening-panel" aria-label="Screening">
      <div className="panel-heading">{heading}<div className="assessment-actions"><RecommendationBadge value={screening.recommendation} /><button className="button button-quiet button-small" disabled={Boolean(busy)} onClick={rescreen}>{busy === "screen" ? "Screening…" : "↻ Re-screen"}</button></div></div>
      <ErrorMessage>{error}</ErrorMessage>
      <div className="screening-score">
        <div className="score-number">{screening.match == null ? "—" : screening.match}<small>%</small></div>
        <div>
          <b>{HEADLINES[screening.recommendation] || "Not screened"}</b>
          {screening.summary && <p>{screening.summary}</p>}
          {screening.experience_note && <span>Experience: {screening.experience_note}</span>}
        </div>
      </div>
      {screening.auto_screened_at && <p className="screening-note">Moved to Screening automatically by this job's rule on {new Date(screening.auto_screened_at).toLocaleString()}.</p>}
      {screening.stale && <p className="screening-note">The job's requirements changed. This application is being screened again.</p>}
      {(screening.strengths.length > 0 || screening.gaps.length > 0) && <div className="screening-columns">
        {screening.strengths.length > 0 && <div><h3>Strengths</h3><ul>{screening.strengths.map(item => <li key={item}>{item}</li>)}</ul></div>}
        {screening.gaps.length > 0 && <div><h3>Gaps</h3><ul>{screening.gaps.map(item => <li key={item}>{item}</li>)}</ul></div>}
      </div>}
      {screening.interview_questions.length > 0 && <div className="screening-questions"><h3>Questions for the interview</h3><ol>{screening.interview_questions.map(item => <li key={item}>{item}</li>)}</ol></div>}
      {canAccept(application.stage, screening.recommendation) && <div className="screening-actions">
        <button className={`button ${screening.recommendation === "shortlist" ? "button-primary" : "button-quiet danger-text"}`} disabled={Boolean(busy)} onClick={accept}>
          {busy === "accept" ? "Saving…" : screening.recommendation === "shortlist" ? "Accept: move to Screening" : "Accept: reject"}
        </button>
      </div>}
      <small className="muted">{screening.source === "ai"
        ? "The summary and questions were written by the AI model from the resume: check them. The match and the recommendation come from the skills found in the resume."
        : "The summary and questions come from the skills found in the resume (no AI model is set up)."}</small>
    </section>
  );
}

/** A job's applications, best match first, with the auto-screen rule and accepting recommendations in bulk. */
export function JobScreeningPanel({ job, onClose, onJobSaved, onChanged }) {
  const toast = useToast();
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState(() => new Set());
  const [busy, setBusy] = useState("");
  const [rule, setRule] = useState({ on: Boolean(job.auto_screen), min: String(job.auto_screen_min_match ?? 70) });

  const load = useCallback(async () => {
    const result = await apiRequest(`/recruitment/jobs/${job.id}/screening?page_size=100`);
    setData(result);
    // Everything with a recommendation to accept starts selected; HR unticks what they disagree with.
    setSelected(new Set(result.items.filter(item => canAccept(item.stage, item.screening?.recommendation)).map(item => item.application_id)));
  }, [job.id]);
  useEffect(() => { load().catch(err => setError(err.message)); }, [load]);

  function toggle(id) {
    setSelected(current => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  }
  async function acceptSelected() {
    const rejecting = data.items.filter(item => selected.has(item.application_id) && item.screening?.recommendation === "not_a_fit").length;
    if (rejecting && !window.confirm(`This rejects ${rejecting} application${rejecting === 1 ? "" : "s"} recommended as not a fit. Continue?`)) return;
    setBusy("accept");
    setError("");
    try {
      // What HR saw for each one: an application whose recommendation changed since is skipped, never applied blindly.
      const expected = Object.fromEntries(data.items.filter(item => selected.has(item.application_id)).map(item => [item.application_id, item.screening?.recommendation]));
      const result = await apiRequest(`/recruitment/jobs/${job.id}/screening/accept`, { method: "POST", body: { application_ids: [...selected], expected } });
      toast.success(`${result.moved_to_screening} moved to Screening${result.rejected ? `, ${result.rejected} rejected` : ""}${result.skipped ? `, ${result.skipped} skipped` : ""}.`);
      await load();
      onChanged?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy("");
    }
  }
  async function saveRule(event) {
    event.preventDefault();
    setBusy("rule");
    setError("");
    try {
      const updated = await apiRequest(`/recruitment/jobs/${job.id}`, { method: "PATCH", body: { auto_screen: rule.on, auto_screen_min_match: Number(rule.min) } });
      onJobSaved?.(updated);
      toast.success(rule.on ? `Applications matching ${Number(rule.min)}% or more now move to Screening automatically.` : "Auto-screen is off: every recommendation waits for you.");
      await load();
      onChanged?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy("");
    }
  }

  const counts = data?.counts;
  return (
    <section className="panel screening-job-panel" aria-label={`Screening for ${job.title}`}>
      <div className="panel-heading"><div><div className="eyebrow">AUTOMATIC SCREENING</div><h2>{job.title}</h2><p className="muted">Every application is matched with the job description when it arrives, best match first. Recommendations wait for you unless the rule below moves strong matches; nobody is rejected automatically.</p></div><button className="button button-quiet button-small" onClick={onClose}>Close</button></div>
      <ErrorMessage>{error}</ErrorMessage>
      {["closed", "archived"].includes(job.status) ? <p className="muted">This job is {job.status}: no new applications arrive, so the auto-screen rule is not shown.</p> : <form className="screening-rule" onSubmit={saveRule} aria-label="Auto-screen rule">
        <label className="screening-rule-toggle"><input type="checkbox" checked={rule.on} onChange={event => setRule({ ...rule, on: event.target.checked })} />Move new applications recommended for the shortlist to Screening automatically</label>
        <label>Minimum match (%)<input type="number" min="50" max="100" step="1" value={rule.min} onChange={event => setRule({ ...rule, min: event.target.value })} /></label>
        <button className="button button-quiet button-small" disabled={busy === "rule"}>{busy === "rule" ? "Saving…" : "Save rule"}</button>
      </form>}
      {!data ? <div className="loading-row"><span className="spinner" />Loading screening…</div> : <>
        <p className="screening-counts">{counts.shortlist} shortlist · {counts.review} review · {counts.not_a_fit} not a fit{counts.pending ? ` · ${counts.pending} not screened yet` : ""}</p>
        {data.items.length === 0 ? <p className="muted">No open applications for this job.</p> : <div className="table-wrap"><table>
          <thead><tr><th><span className="sr-only">Select</span></th><th>Candidate</th><th>Match</th><th>Recommendation</th><th>Summary</th><th>Stage</th></tr></thead>
          <tbody>{data.items.map(item => {
            const screening = item.screening;
            const actionable = canAccept(item.stage, screening?.recommendation);
            return <tr key={item.application_id}>
              <td><input type="checkbox" aria-label={`Select ${item.candidate_name}`} disabled={!actionable} checked={actionable && selected.has(item.application_id)} onChange={() => toggle(item.application_id)} /></td>
              <td><Link className="text-link" to={`/recruitment/${item.application_id}`}><b>{item.candidate_name}</b></Link>{screening?.experience_note && <small className="screening-experience">{screening.experience_note}</small>}</td>
              <td><b className="ats-table-score">{screening?.match == null ? "—" : `${screening.match}%`}</b></td>
              <td><RecommendationBadge value={screening?.recommendation} />{screening?.auto_screened_at && <small className="screening-experience">Moved by the rule</small>}</td>
              <td className="screening-summary-cell">{screening?.summary || "—"}</td>
              <td><StageBadge stage={item.stage} /></td>
            </tr>;
          })}</tbody>
        </table></div>}
        <div className="screening-actions">
          <button className="button button-primary" disabled={!selected.size || Boolean(busy)} onClick={acceptSelected}>{busy === "accept" ? "Saving…" : `Accept ${selected.size} recommendation${selected.size === 1 ? "" : "s"}`}</button>
          <small className="muted">Shortlist moves to Screening, not a fit is rejected. Candidates to review need your decision on their page.</small>
        </div>
      </>}
    </section>
  );
}
