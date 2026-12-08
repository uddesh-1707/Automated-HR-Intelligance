import { useEffect, useRef, useState } from "react";
import { apiRequest } from "../services/api";
import { emitDataChanged } from "../services/events";
import { changedFields, formFromJob, jobBody } from "../services/jobForm";
import JobFields from "./JobFields";
import { ToolResult } from "./RecruitmentAssistant";

const EMPLOYEE_PROMPTS = ["How many leaves do I have?", "My attendance this month", "Latest payslip", "Apply CL tomorrow because of a family function"];
const HR_PROMPTS = ["Pending leave requests", "Who is on leave today?", "Hiring summary", "List open jobs", "Create a job for Data Analyst", "Headcount", "Unread notifications"];
// A request for a new job posting (matches the assistant's own rule), so the wait message can say what is happening.
const JOB_REQUEST = /\b(?:create|add|open|draft|post)\s+(?:a|an|another)\b.{0,25}\b(?:job|posting|role|position|opening|vacancy)\b|\bnew\s+(?:\w+\s+)?(?:job|posting|role|position|opening|vacancy)\b|\b(?:create|add|post)\s+(?:job|posting|role|position|opening|vacancy)\b/i;
// Which specialist answered (the supervisor picks one per message).
const SPECIALIST_LABELS = {
  time: "Leave and attendance", people: "People", payroll: "Payroll", documents: "Documents", recruitment: "Recruitment", general: "General"
};

/** An interview scheduling plan from the Recruitment specialist. Nothing is booked until HR confirms the plan. */
function PlanCard({ plan, onChange }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function run(path) {
    setBusy(true);
    setError("");
    try {
      const updated = await apiRequest(`/interviews/scheduling-plans/${plan.plan_id}/${path}`, { method: "POST" });
      onChange({ ...plan, ...updated });
      emitDataChanged("schedule");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="agent-plan" aria-label="Interview scheduling plan">
      <ToolResult tool={{ name: "prepare_interview_schedule", result: plan }} busy={busy}
        onConfirm={() => run("confirm")} onResend={() => run("resend-notifications")} />
      {error && <small className="agent-action-error">{error}</small>}
    </div>
  );
}

// The server answered (it refused, or ran it and it failed): the proposal is closed there, so the card stops offering
// the buttons. A 409 on an open card means it expired or was already decided. No status (offline): nothing changed.
function afterError(action, err) {
  if (!err.status || err.status === 404) return action;
  const expired = err.status === 409 && /expired/i.test(err.message);
  return { ...action, status: expired ? "expired" : "failed", editable: false, error: err.message };
}

const IST_DATE = new Intl.DateTimeFormat("en-IN", { day: "2-digit", month: "short", year: "numeric", timeZone: "Asia/Kolkata" });

function experienceText(low) {
  if (low == null) return "Not set";
  return low === 0 ? "Open to freshers" : `${low}+ years`;
}

/**
 * A job posting the assistant drafted. Every field is visible; the ones it suggested are marked. HR accepts it as it is,
 * edits any field (saved to the proposal, nothing created yet), or rejects it.
 */
function JobDraftCard({ action, onChange }) {
  const args = action.args;
  const suggested = args.assumed || [];
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(args.title);
  const [details, setDetails] = useState(() => formFromJob(args));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const tag = (...keys) => keys.some(key => suggested.includes(key)) ? <small className="job-suggested">Suggested</small> : null;

  async function decide(kind) {
    setBusy(true);
    setError("");
    try {
      const updated = await apiRequest(`/agent/actions/${action.id}/${kind}`, { method: "POST" });
      onChange(updated);
      if (updated.status === "executed") emitDataChanged("agent");
    } catch (err) {
      setError(err.message);
      onChange(afterError(action, err));
    } finally {
      setBusy(false);
    }
  }

  function startEdit() {
    setTitle(args.title);
    setDetails(formFromJob(args));
    setError("");
    setEditing(true);
  }

  async function save(event) {
    event.preventDefault();
    const changes = changedFields(jobBody(args.title, formFromJob(args)), jobBody(title, details));
    if (!Object.keys(changes).length) { setEditing(false); return; }
    setBusy(true);
    setError("");
    try {
      const updated = await apiRequest(`/agent/actions/${action.id}`, { method: "PATCH", body: { args: changes } });
      onChange(updated);
      setEditing(false);
    } catch (err) {
      setError(err.message);  // the form stays open so nothing typed is lost
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="agent-action agent-action-proposed agent-job-draft" aria-label="Job posting draft">
      <div className="eyebrow">{action.awaiting ? "JOB POSTING DRAFT · ANSWER THE QUESTION ABOVE, OR EDIT HERE" : "JOB POSTING DRAFT · NEEDS YOUR DECISION"}</div>
      {editing ? (
        <form onSubmit={save} aria-label="Edit job draft">
          <JobFields title={title} onTitle={setTitle} details={details} onDetails={setDetails} suggested={suggested} />
          {error && <small className="agent-action-error">{error}</small>}
          <div className="form-actions">
            <button type="button" className="button button-quiet" disabled={busy} onClick={() => setEditing(false)}>Discard edits</button>
            <button className="button button-primary" disabled={busy}>{busy ? "Saving…" : "Save changes"}</button>
          </div>
        </form>
      ) : <>
        <h3>{args.title}</h3>
        <dl className="agent-job-facts">
          <div><dt>Department {tag("department")}</dt><dd>{args.department || "Not set"}</dd></div>
          <div><dt>Minimum experience {tag("minimum_experience")}</dt><dd>{experienceText(args.minimum_experience)}</dd></div>
          <div><dt>Deadline {tag("deadline")}</dt><dd>{args.deadline ? IST_DATE.format(new Date(args.deadline)) : "Not set"}</dd></div>
        </dl>
        <div className="agent-job-section"><strong>Description {tag("description")}</strong><p>{args.description || "No description yet. Press Edit to add one; it's needed to publish."}</p></div>
        {args.responsibilities?.length > 0 && <div className="agent-job-section"><strong>Responsibilities {tag("responsibilities")}</strong><ul>{args.responsibilities.map(item => <li key={item}>{item}</li>)}</ul></div>}
        <div className="agent-job-section"><strong>Required skills {tag("required_skills")}</strong><p>{args.required_skills?.join(", ") || "None yet"}</p></div>
        {args.preferred_skills?.length > 0 && <div className="agent-job-section"><strong>Preferred skills {tag("preferred_skills")}</strong><p>{args.preferred_skills.join(", ")}</p></div>}
        {error && <small className="agent-action-error">{error}</small>}
        <div className="form-actions">
          <button type="button" className="button button-quiet danger-text" disabled={busy} onClick={() => decide("cancel")}>Reject</button>
          <button type="button" className="button button-quiet" disabled={busy} onClick={startEdit}>Edit</button>
          <button type="button" className="button button-primary" disabled={busy} onClick={() => decide("confirm")}>{busy ? "Working…" : "Accept"}</button>
        </div>
      </>}
    </div>
  );
}

/** One proposed change. Nothing happens until the person presses Confirm (Accept for a job draft). */
function ActionCard({ action, onChange }) {
  if (action.status === "proposed" && action.editable && action.args && action.tool === "create_job_draft") {
    return <JobDraftCard action={action} onChange={onChange} />;
  }
  return <DecisionCard action={action} onChange={onChange} />;
}

function DecisionCard({ action, onChange }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function decide(kind) {
    setBusy(true);
    setError("");
    try {
      const updated = await apiRequest(`/agent/actions/${action.id}/${kind}`, { method: "POST" });
      onChange(updated);
      if (updated.status === "executed") emitDataChanged("agent");
    } catch (err) {
      setError(err.message);
      onChange(afterError(action, err));
    } finally {
      setBusy(false);
    }
  }

  const open = action.status === "proposed";
  return (
    <div className={`agent-action agent-action-${action.status}`} aria-label="Suggested change">
      <div className="eyebrow">{open ? "NEEDS YOUR CONFIRMATION" : action.status.toUpperCase()}</div>
      <p>{action.summary}</p>
      {action.status === "executed" && (action.tool === "create_job_draft"
        ? <small className="muted">Done. Saved as a draft: publish it from <a href="/recruitment">Recruitment</a>.</small>
        : <small className="muted">Done.</small>)}
      {action.error && <small className="agent-action-error">{action.error}</small>}
      {error && !action.error && <small className="agent-action-error">{error}</small>}
      {open && (
        <div className="form-actions">
          <button type="button" className="button button-quiet" disabled={busy} onClick={() => decide("cancel")}>Cancel</button>
          <button type="button" className="button button-primary" disabled={busy} onClick={() => decide("confirm")}>{busy ? "Working…" : "Confirm"}</button>
        </div>
      )}
    </div>
  );
}

/** Chat with the HR assistant. Used as a floating panel (employees) and as a page (HR). */
export default function AgentChat({ isHr = false, floating = false, onClose }) {
  const [messages, setMessages] = useState([]);
  const [conversationId, setConversationId] = useState(null);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [waitText, setWaitText] = useState("Thinking…");
  const [error, setError] = useState("");
  const endRef = useRef(null);
  const slowTimer = useRef(null);

  useEffect(() => { endRef.current?.scrollIntoView?.({ block: "end" }); }, [messages]);
  useEffect(() => () => clearTimeout(slowTimer.current), []);

  async function send(text) {
    const message = text.trim();
    if (!message || sending) return;
    setInput("");
    setError("");
    // Drafting a job asks the AI model to write the posting, which can take a while on a free tier: say so.
    setWaitText(JOB_REQUEST.test(message) ? "Drafting the job posting… this can take up to half a minute." : "Thinking…");
    clearTimeout(slowTimer.current);
    slowTimer.current = setTimeout(() => setWaitText(current => current === "Thinking…" ? "Still working… the AI model is taking a moment." : current), 8000);
    setSending(true);
    setMessages(current => [...current, { role: "user", content: message }]);
    try {
      const result = await apiRequest("/agent/chat", { method: "POST", body: { message, conversation_id: conversationId } });
      setConversationId(result.conversation_id);
      // A reply that returns a proposal again (a job draft after each answer) moves its card to the newest message.
      const returned = new Set((result.actions || []).map(action => action.id));
      setMessages(current => [
        ...current.map(item => (item.actions?.some(action => returned.has(action.id))
          ? { ...item, actions: item.actions.filter(action => !returned.has(action.id)) } : item)),
        { role: "assistant", content: result.reply, actions: result.actions, plans: result.plans || [], mode: result.mode, specialist: result.specialist }
      ]);
    } catch (err) {
      setError(err.message);
    } finally {
      clearTimeout(slowTimer.current);
      setSending(false);
    }
  }

  function updateAction(updated) {
    setMessages(current => current.map(item => (
      item.actions ? { ...item, actions: item.actions.map(a => (a.id === updated.id ? { ...a, ...updated } : a)) } : item
    )));
  }

  function updatePlan(updated) {
    setMessages(current => current.map(item => (
      item.plans ? { ...item, plans: item.plans.map(p => (p.plan_id === updated.plan_id ? updated : p)) } : item
    )));
  }

  function newChat() {
    setMessages([]);
    setConversationId(null);
    setError("");
  }

  const prompts = isHr ? HR_PROMPTS : EMPLOYEE_PROMPTS;
  return (
    <section className={`panel agent-chat${floating ? " assistant-floating-panel" : ""}`} aria-label="HR assistant">
      <div className="panel-heading">
        <div><div className="eyebrow">HR ASSISTANT</div><h2>Ask about {isHr ? "leave, people, hiring and notifications" : "your leave, attendance and pay"}</h2></div>
        <div className="agent-chat-tools">
          {messages.length > 0 && <button type="button" className="button button-quiet" onClick={newChat}>New chat</button>}
          {floating && onClose && <button type="button" className="icon-button" aria-label="Close HR assistant" onClick={onClose}>×</button>}
        </div>
      </div>
      <div className="agent-messages" aria-live="polite">
        {messages.length === 0 && (
          <div className="agent-empty">
            <p className="muted">Changes I suggest wait for you to press Confirm.</p>
            <div className="assistant-job-choices">
              {prompts.map(prompt => <button key={prompt} type="button" className="button button-quiet" onClick={() => send(prompt)}>{prompt}</button>)}
            </div>
          </div>
        )}
        {messages.map((item, index) => (
          <div key={index} className={`agent-message agent-message-${item.role}`}>
            {item.role === "assistant" && item.specialist && (
              <span className="agent-specialist">{SPECIALIST_LABELS[item.specialist] || item.specialist}</span>
            )}
            <div className="agent-bubble">{item.content}</div>
            {item.actions?.map(action => <ActionCard key={action.id} action={action} onChange={updateAction} />)}
            {item.plans?.map(plan => <PlanCard key={plan.plan_id} plan={plan} onChange={updatePlan} />)}
          </div>
        ))}
        {sending && <div className="loading-row" role="status"><span className="spinner" />{waitText}</div>}
        <div ref={endRef} />
      </div>
      {error && <p className="alert alert-error">{error}</p>}
      <form className="agent-input" onSubmit={event => { event.preventDefault(); send(input); }}>
        <input aria-label="Message the HR assistant" maxLength="1000" value={input} onChange={event => setInput(event.target.value)}
          placeholder={isHr ? "e.g. Pending leave requests" : "e.g. How many leaves do I have?"} />
        <button className="button button-primary" disabled={sending || !input.trim()}>Send</button>
      </form>
    </section>
  );
}
