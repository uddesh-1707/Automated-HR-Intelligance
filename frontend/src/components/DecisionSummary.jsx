import { useEffect, useState } from "react";
import { apiRequest } from "../services/api";

const VERDICTS = {
  ready_for_offer: "Ready for an offer decision",
  not_selected: "Not selected in a round",
  on_hold: "On hold",
  awaiting_feedback: "Waiting for feedback",
  scheduled: "Next interview booked",
  in_progress: "In progress",
  not_started: "Not interviewed yet",
  no_rounds: "No rounds configured",
  offer: "At the offer stage",
  hired: "Hired",
  rejected: "Rejected"
};

function roundState(row) {
  if (row.status === "completed") return (row.outcome || "pending_evaluation").replaceAll("_", " ");
  return row.status.replaceAll("_", " ");
}

/** Every round's outcome, rating and feedback in one place, with where the candidate stands. Describes; never decides. */
export default function DecisionSummary({ applicationId, refreshKey = "" }) {
  const [summary, setSummary] = useState(null);
  useEffect(() => {
    let live = true;
    apiRequest(`/recruitment/applications/${applicationId}/decision-summary`)
      .then(result => { if (live) setSummary(result); })
      .catch(() => { if (live) setSummary(null); });
    return () => { live = false; };
  }, [applicationId, refreshKey]);
  if (!summary || !summary.rounds_total) return null;
  return (
    <section className="panel decision-summary" aria-labelledby="decision-summary-title">
      <div className="panel-heading"><div><div className="eyebrow">DECISION SUMMARY · YOU DECIDE</div><h2 id="decision-summary-title">{VERDICTS[summary.verdict] || summary.verdict}</h2><p className="muted">{summary.next_step}</p></div>
        <div className="decision-figures"><span><b>{summary.rounds_passed}/{summary.rounds_total}</b> rounds passed</span>{summary.average_rating != null && <span><b>{summary.average_rating}</b>/5 average rating</span>}{summary.screening?.match != null && <span><b>{summary.screening.match}%</b> resume match</span>}</div>
      </div>
      <ol className="decision-rounds">{summary.rounds.map(row => (
        <li key={row.round_id}>
          <div className="decision-round-head"><b>{row.order}. {row.name}</b><span className={`badge outcome-${row.outcome || row.status}`}>{roundState(row)}</span>{row.rating != null && <small>Rating {row.rating}/5</small>}{row.evaluation_source && <small>Recorded by {row.evaluation_source === "interviewer" ? "the interviewer" : "HR"}</small>}</div>
          {row.evaluations?.length > 0
            ? row.evaluations.map((entry, index) => <blockquote key={`${row.round_id}-${index}`}><span>{entry.interviewer_email} · {entry.outcome?.replaceAll("_", " ")}{entry.rating != null ? ` · ${entry.rating}/5` : ""}</span><p>{entry.feedback}</p></blockquote>)
            : row.feedback && <blockquote><p>{row.feedback}</p></blockquote>}
        </li>
      ))}</ol>
    </section>
  );
}
