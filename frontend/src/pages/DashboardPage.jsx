import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiRequest } from "../services/api";
import { ErrorMessage } from "../components/Feedback";
import { todayIst } from "../services/attendanceOptions";
import BarList from "../components/BarList";

/** 3 of 8 → "38% of all". */
function percentOf(part, total) {
  return `${Math.round((100 * part) / total)}% of all`;
}

/** "2026-12-07" → "Monday, 7 December", read as a calendar date (IST business day), not a browser-zone instant. */
function formatIstDay(dateKey) {
  return new Date(`${dateKey}T00:00:00`).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
}

function formatDate(value, zone) {
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short", timeZone: zone || undefined }).format(new Date(value));
}

export default function DashboardPage() {
  const [summary, setSummary] = useState(null);
  const [interviews, setInterviews] = useState([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    Promise.all([apiRequest("/recruitment/dashboard/summary"), apiRequest("/interviews?upcoming_only=true&page_size=5")])
      .then(([counts, upcoming]) => {
        setSummary(counts);
        setInterviews(upcoming.items);
      })
      .catch(err => setError(err.message))
      .finally(() => setLoading(false));
  }, []);
  return (
    <div>
      <div className="page-heading"><div><div className="eyebrow">{formatIstDay(todayIst()).toUpperCase()}</div><h1>Recruitment overview</h1><p className="muted">Applications, interviews and open roles across all jobs.</p></div><Link className="button button-primary" to="/recruitment">View recruitment <span>→</span></Link></div>
      <ErrorMessage>{error}</ErrorMessage>
      <section className="metric-grid">
        {[["Applications", summary?.total_applications ?? "—", "Across your open roles", "♙", "blue"], ["Needs review", summary?.needs_review ?? "—", "Ready for your review", "⌕", "amber"], ["In interviews", summary?.in_interview ?? "—", "At the interview stage", "◷", "violet"], ["Open roles", summary?.open_jobs ?? "—", "Accepting applications", "↗", "green"]].map(([title, value, caption, icon, color]) => <article className="metric-card" key={title}><div className={`metric-icon ${color}`}>{icon}</div><span>{title}</span><strong>{loading ? <i className="skeleton" /> : value}</strong><small>{caption}</small></article>)}
      </section>
      <div className="dashboard-grid">
        <section className="panel"><div className="panel-heading"><div><div className="eyebrow">UP NEXT</div><h2>Upcoming interviews</h2></div><Link to="/interviews" className="text-link">View schedule →</Link></div>
          {loading ? <div className="loading-row"><span className="spinner" />Loading schedule…</div> : interviews.length ? <div className="interview-list">{interviews.map(item => <div className="interview-row" key={item.id}><div className="date-tile"><strong>{new Date(item.starts_at).toLocaleDateString(undefined, { day: "2-digit" })}</strong><small>{new Date(item.starts_at).toLocaleDateString(undefined, { month: "short" })}</small></div><div className="interview-person"><b>{item.candidate_name}</b><span>{item.job_title} · {item.interview_type}</span></div><div className="interview-date">{formatDate(item.starts_at, item.timezone)}<small>{item.timezone}</small></div></div>)}</div> : <div className="empty-inline"><span>◷</span><div><b>No upcoming interviews</b><p>Interviews you schedule appear here.</p></div></div>}
        </section>
        <div className="dashboard-side">
          <section className="panel" aria-label="Where applications stand"><div className="eyebrow">APPLICATIONS</div><h2>Share of all applications</h2>
            {loading ? <div className="loading-row"><span className="spinner" />Loading counts…</div> : summary?.total_applications ? <BarList label="Applications by stage" max={summary.total_applications} items={[
              { key: "review", label: "Waiting for review", value: summary.needs_review, note: percentOf(summary.needs_review, summary.total_applications) },
              { key: "interview", label: "At interview stage", value: summary.in_interview, note: percentOf(summary.in_interview, summary.total_applications) },
            ]} /> : <div className="empty-inline"><span>♙</span><div><b>No applications yet</b><p>Counts appear once people apply.</p></div></div>}
          </section>
          <section className="panel pipeline-panel"><div className="eyebrow">NEXT STEPS</div><h2>Hiring workflow</h2><div className="pipeline-step"><span>01</span><div><b>Review new applications</b><small>Check the parsed resume details before you confirm them</small></div></div><div className="pipeline-step"><span>02</span><div><b>Schedule interviews</b><small>Set up rounds for each job, then pick dates on the Interviews page</small></div></div><Link to="/recruitment" className="text-link">Open applications →</Link></section>
        </div>
      </div>
    </div>
  );
}

