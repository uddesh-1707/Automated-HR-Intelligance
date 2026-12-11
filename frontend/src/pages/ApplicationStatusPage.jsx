import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ErrorMessage } from "../components/Feedback";
import { apiRequest } from "../services/api";

const day = value => value ? new Date(`${value}T00:00:00`).toLocaleDateString(undefined, { dateStyle: "long" }) : "";

// The candidate's personal link from the "application received" email (or one HR sent). Read-only; no login.
// The token goes in the request body, never in an API URL, so it stays out of server access logs.
export default function ApplicationStatusPage() {
  const [params] = useSearchParams();
  const token = params.get("token") || "";
  const [status, setStatus] = useState(null);
  const [error, setError] = useState(token ? "" : "This link is missing its code. Open the link from your email again.");

  useEffect(() => {
    if (!token) return undefined;
    let live = true;
    apiRequest("/recruitment/public/application-status", { method: "POST", body: { token } })
      .then(result => { if (live) setStatus(result); })
      .catch(err => { if (live) setError(err.message); });
    return () => { live = false; };
  }, [token]);

  return (
    <div className="public-page">
      <main className="public-layout status-layout">
        <section className="panel application-status">
          {error ? <ErrorMessage>{error}</ErrorMessage> : !status ? (
            <div className="loading-row" role="status"><span className="spinner" />Opening your application…</div>
          ) : (
            <>
              <div className="eyebrow">{status.company_name ? `${status.company_name} · ` : ""}YOUR APPLICATION</div>
              <h1>{status.job_title}</h1>
              <p className="muted">
                {status.candidate_first_name ? `Hello ${status.candidate_first_name}. ` : ""}
                You applied on {day(status.applied_on)}{status.location ? ` · ${status.location}` : ""}.
              </p>
              <ol className="status-steps" aria-label="Application steps">
                {status.steps.map(step => (
                  <li key={step.key} className={`status-step ${step.state}`} aria-current={step.state === "current" ? "step" : undefined}>
                    <span aria-hidden="true">{step.state === "done" ? "✓" : ""}</span>{step.label}
                  </li>
                ))}
              </ol>
              <div className="status-now" role="status">
                <b>{status.title}</b>
                <p>{status.message}</p>
              </div>
              {status.upcoming_interviews.length > 0 && (
                <div>
                  <h2>Your interviews</h2>
                  <ul className="status-interviews">
                    {status.upcoming_interviews.map(item => (
                      <li key={`${item.round}-${item.date}-${item.time}`}>
                        <b>{item.round}</b>
                        <span>{day(item.date)} at {item.time} ({item.timezone}){item.duration_minutes ? ` · ${item.duration_minutes} min` : ""}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {status.interviews_completed > 0 && <p className="muted">Interviews held so far: {status.interviews_completed}.</p>}
              {status.offer?.answer_by && <p>Please answer the offer by {day(status.offer.answer_by)}.</p>}
              {status.offer?.joining_date && <p>Joining date: {day(status.offer.joining_date)}.</p>}
              <p className="muted small-print">
                Last updated {day(status.updated_at)}.{" "}
                {status.contact_email ? <>Questions? Contact the hiring team at <a href={`mailto:${status.contact_email}`}>{status.contact_email}</a>.</> : "Questions? Reply to any email from the hiring team."}
              </p>
            </>
          )}
        </section>
      </main>
    </div>
  );
}
