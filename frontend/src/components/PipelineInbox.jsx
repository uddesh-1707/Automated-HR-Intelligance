import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiRequest } from "../services/api";
import { emitDataChanged, useDataRefresh } from "../services/events";
import { ToolResult } from "./RecruitmentAssistant";
import { useToast } from "./Toast";

/** What the hiring pipeline prepared by itself and that waits for HR: plans to confirm, emails to approve, decisions. */
export default function PipelineInbox({ highlightPlanId = "", onBooked }) {
  const [waiting, setWaiting] = useState(null);
  const [plans, setPlans] = useState([]);
  const [busyPlan, setBusyPlan] = useState("");
  const [error, setError] = useState("");
  const toast = useToast();

  const load = useCallback(async () => {
    try {
      const found = await apiRequest("/recruitment/pipeline/waiting");
      const ids = found.plans.map(plan => plan.plan_id);
      // A plan opened from a notification is shown even after it was confirmed, so the link never lands on nothing.
      if (highlightPlanId && !ids.includes(highlightPlanId)) ids.unshift(highlightPlanId);
      const loaded = await Promise.all(ids.map(id => apiRequest(`/interviews/scheduling-plans/${id}`).catch(() => null)));
      setWaiting(found);
      setPlans(loaded.filter(Boolean));
      setError("");
    } catch (err) {
      setError(err.message);
    }
  }, [highlightPlanId]);
  useEffect(() => { load(); }, [load]);
  useDataRefresh(load, { interval: 60000 });

  async function run(planId, path, done) {
    setBusyPlan(planId);
    try {
      const result = await apiRequest(`/interviews/scheduling-plans/${planId}/${path}`, { method: "POST" });
      done(result);
      emitDataChanged("schedule");
      onBooked?.();
      await load();
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusyPlan("");
    }
  }
  const confirm = planId => run(planId, "confirm", result => {
    const booked = result.counts?.scheduled || 0;
    if (booked) toast.success(`${booked} interview${booked === 1 ? " is" : "s are"} booked.`);
    else toast.error("No interview could be booked. The plan shows why.");
  });
  const resend = planId => run(planId, "resend-notifications", () => toast.success("Email retry finished."));

  if (error) return <section className="panel pipeline-inbox"><p role="alert">Could not load what is waiting for you: {error}</p></section>;
  if (!waiting) return null;
  const { email_drafts: drafts, ready_for_offer: ready, not_selected: notSelected } = waiting;
  const total = plans.filter(plan => plan.status === "awaiting_confirmation").length + drafts.length + ready.length + notSelected.length;
  if (!total && !plans.length) return null;
  return (
    <section className="panel pipeline-inbox" aria-labelledby="pipeline-inbox-title">
      <div className="panel-heading"><div><div className="eyebrow">PIPELINE</div><h2 id="pipeline-inbox-title">Waiting for you <span className="count-pill">{total}</span></h2></div><span className="subtle-label">Prepared automatically after each hiring event; nothing is booked or sent until you confirm</span></div>
      {plans.length > 0 && <div className="pipeline-group"><h3>Interview plans to confirm</h3>{plans.map(plan => (
        <div key={plan.plan_id} className={plan.plan_id === highlightPlanId ? "pipeline-item pipeline-item-highlight" : "pipeline-item"}>
          <ToolResult tool={{ name: "prepare_interview_schedule", result: plan }} busy={busyPlan === plan.plan_id} onConfirm={confirm} onResend={resend} />
        </div>
      ))}</div>}
      {drafts.length > 0 && <div className="pipeline-group"><h3>Emails to approve</h3>{drafts.map(item => (
        <div key={item.email_log_id} className="pipeline-item"><b>{item.candidate_name}</b> · {item.job_title}<p>{item.subject}</p><Link className="text-link" to={`/recruitment/${item.application_id}`}>Review and send →</Link></div>
      ))}</div>}
      {ready.length > 0 && <div className="pipeline-group"><h3>Ready for an offer decision</h3>{ready.map(item => (
        <div key={item.application_id} className="pipeline-item"><b>{item.candidate_name}</b> · {item.job_title}<p>{item.status}</p><Link className="text-link" to={`/recruitment/${item.application_id}`}>Decide →</Link></div>
      ))}</div>}
      {notSelected.length > 0 && <div className="pipeline-group"><h3>Not selected after a round</h3>{notSelected.map(item => (
        <div key={item.application_id} className="pipeline-item"><b>{item.candidate_name}</b> · {item.job_title}<p>{item.status}. Reject to prepare the rejection email, or keep the application open.</p><Link className="text-link" to={`/recruitment/${item.application_id}`}>Decide →</Link></div>
      ))}</div>}
    </section>
  );
}
