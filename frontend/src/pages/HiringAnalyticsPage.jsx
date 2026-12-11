import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import BarList from "../components/BarList";
import { ErrorMessage } from "../components/Feedback";
import { apiRequest } from "../services/api";
import { todayIst } from "../services/attendanceOptions";

function daysBefore(isoDay, days) {
  const date = new Date(`${isoDay}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() - days);
  return date.toISOString().slice(0, 10);
}

const percent = value => value === null || value === undefined ? "—" : `${value}%`;
const days = value => value === null || value === undefined ? "—" : `${value} d`;

// Hiring funnel for applications received in a date range: conversion, drop-off, time to hire, offers, sources.
// Counts only: no candidate names or pay.
export default function HiringAnalyticsPage() {
  const today = todayIst();
  const [filters, setFilters] = useState({ job_id: "", date_from: daysBefore(today, 89), date_to: today });
  const [jobs, setJobs] = useState([]);
  const [report, setReport] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    apiRequest("/recruitment/jobs").then(setJobs).catch(() => setJobs([]));
  }, []);

  useEffect(() => {
    let live = true;
    setLoading(true);
    setError("");
    const params = new URLSearchParams(Object.entries(filters).filter(([, value]) => value));
    apiRequest(`/recruitment/analytics?${params}`)
      .then(result => { if (live) setReport(result); })
      .catch(err => { if (live) setError(err.message); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [filters]);

  const change = event => setFilters(current => ({ ...current, [event.target.name]: event.target.value }));
  const hiredShare = report?.stages?.[report.stages.length - 1]?.of_applied;

  return (
    <div className="analytics-page">
      <div className="page-heading">
        <div>
          <div className="eyebrow">HIRING</div>
          <h1>Hiring analytics</h1>
          <p className="muted">How applications received in the chosen period moved through the pipeline. Each application counts at the furthest stage it reached.</p>
        </div>
      </div>

      <form className="panel analytics-filters" onSubmit={event => event.preventDefault()} aria-label="Filters">
        <label>Job
          <select name="job_id" value={filters.job_id} onChange={change}>
            <option value="">All jobs</option>
            {jobs.map(job => <option key={job.id} value={job.id}>{job.title}</option>)}
          </select>
        </label>
        <label>Applied from<input type="date" name="date_from" value={filters.date_from} max={filters.date_to} onChange={change} /></label>
        <label>to<input type="date" name="date_to" value={filters.date_to} min={filters.date_from} onChange={change} /></label>
      </form>

      {error && <ErrorMessage>{error}</ErrorMessage>}
      {loading && !report ? <div className="loading-row" role="status"><span className="spinner" />Loading analytics…</div> : report && (
        <>
          <section className="metric-grid" aria-label="Key figures">
            {[
              ["Applications", report.applications, `${report.open} still open`, "♙", "blue"],
              ["Hired", report.hired, `${percent(hiredShare)} of applications`, "✓", "green"],
              ["Time to hire", days(report.time_to_hire.median_days), report.time_to_hire.count ? `Median of ${report.time_to_hire.count} hire(s)` : "No hires in this period", "◷", "violet"],
              ["Offer acceptance", percent(report.offers.acceptance_rate), `${report.offers.sent} offer(s) sent`, "↗", "amber"],
            ].map(([title, value, caption, icon, color]) => (
              <article className="metric-card" key={title}><div className={`metric-icon ${color}`}>{icon}</div><span>{title}</span><strong>{value}</strong><small>{caption}</small></article>
            ))}
          </section>

          {report.applications === 0 ? <div className="panel empty-state"><p>No applications were received in this period.</p></div> : (
            <div className="analytics-grid">
              <section className="panel" aria-label="Funnel">
                <div className="eyebrow">FUNNEL</div><h2>Furthest stage reached</h2>
                <BarList label="Applications by furthest stage" max={report.applications} items={report.stages.map(stage => ({
                  key: stage.key, label: stage.label, value: stage.count,
                  note: stage.from_previous === null ? undefined : ` · ${stage.from_previous}% of previous`,
                }))} />
                <p className="muted">Time to first interview: {days(report.time_to_first_interview.median_days)} (median).</p>
              </section>

              <section className="panel" aria-label="Drop-off">
                <div className="eyebrow">DROP-OFF</div><h2>Where rejected candidates stopped</h2>
                {report.rejected ? <BarList label="Rejected after each stage" items={report.drop_off.map(item => ({ key: item.key, label: item.label, value: item.rejected }))} />
                  : <p className="muted">Nobody from this period has been rejected.</p>}
              </section>

              <section className="panel" aria-label="Offers">
                <div className="eyebrow">OFFERS</div><h2>Offers sent</h2>
                <dl className="detail-grid">
                  <dt>Sent</dt><dd>{report.offers.sent}</dd>
                  <dt>Accepted</dt><dd>{report.offers.accepted}</dd>
                  <dt>Declined</dt><dd>{report.offers.declined}</dd>
                  <dt>Expired</dt><dd>{report.offers.expired}</dd>
                  <dt>Waiting for an answer</dt><dd>{report.offers.waiting}</dd>
                  <dt>Withdrawn</dt><dd>{report.offers.withdrawn}</dd>
                </dl>
              </section>

              <section className="panel" aria-label="Sources">
                <div className="eyebrow">SOURCES</div><h2>Where applications came from</h2>
                <div className="table-wrap"><table>
                  <thead><tr><th>Source</th><th>Applications</th><th>Interviewed</th><th>Hired</th><th>Hire rate</th></tr></thead>
                  <tbody>{report.sources.map(row => (
                    <tr key={row.key}><td>{row.label}</td><td>{row.applications}</td><td>{row.interviewed}</td><td>{row.hired}</td><td>{percent(row.hire_rate)}</td></tr>
                  ))}</tbody>
                </table></div>
              </section>
            </div>
          )}

          {report.jobs.length > 0 && (
            <section className="panel" aria-label="Jobs">
              <div className="eyebrow">JOBS</div><h2>By job</h2>
              <div className="table-wrap"><table>
                <thead><tr><th>Job</th><th>Status</th><th>Openings</th><th>Applications</th><th>Interviewed</th><th>Offers</th><th>Hired</th><th>Time to fill</th></tr></thead>
                <tbody>{report.jobs.map(row => (
                  <tr key={row.job_id}>
                    <td><button type="button" className="text-link" onClick={() => setFilters(current => ({ ...current, job_id: row.job_id }))}>{row.title}</button></td>
                    <td>{row.status ? <span className={`badge job-status-${row.status}`}>{row.status}</span> : "—"}</td>
                    <td>{row.openings}</td><td>{row.applications}</td><td>{row.interviewed}</td><td>{row.offers}</td><td>{row.hired}</td><td>{days(row.time_to_fill_days)}</td>
                  </tr>
                ))}</tbody>
              </table></div>
              <p className="muted">Time to fill: from the job's first publication to its first confirmed hire among these applications.</p>
            </section>
          )}
          <p className="muted"><Link to="/recruitment" className="text-link">Open applications →</Link></p>
        </>
      )}
    </div>
  );
}
