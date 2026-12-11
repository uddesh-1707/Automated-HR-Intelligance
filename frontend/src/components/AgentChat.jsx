import { useEffect, useRef, useState } from "react";
import { useAuth } from "../context/AuthContext";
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

/** "recruitment+time" when several specialists answered parts of one message; "asked …" names those consulted. */
export function specialistLabel(specialist, consulted = []) {
  const names = String(specialist || "general").split("+").map(name => SPECIALIST_LABELS[name] || name);
  const asked = consulted.map(name => SPECIALIST_LABELS[name] || name);
  return names.join(" + ") + (asked.length ? ` · asked ${asked.join(", ")}` : "");
}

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

const ROUND_TYPES = ["technical", "phone", "video", "onsite", "other"];

function roundsForm(rounds) {
  return rounds.map(round => ({
    name: round.name, interview_type: round.interview_type, duration_minutes: String(round.duration_minutes),
    interviewers: (round.interviewers || []).join(", "), location: round.location || "", requires_hr: Boolean(round.requires_hr)
  }));
}

function roundsBody(form) {
  return form.map(round => ({
    name: round.name.trim(), interview_type: round.interview_type, duration_minutes: Number(round.duration_minutes),
    interviewers: round.interviewers.split(/[\s,;]+/).map(email => email.trim()).filter(Boolean),
    interviewer_names: [], location: round.location.trim() || null, requires_hr: round.requires_hr
  }));
}

/**
 * A job's interview rounds, as the Recruitment specialist proposed them after asking People who could interview and
 * Time who is on leave. HR accepts (saves the rounds, and prepares the first round's schedule when asked), edits or
 * rejects. Nothing is saved before Accept and nothing is booked until the plan is confirmed.
 */
function RoundsCard({ action, onChange }) {
  const args = action.args;
  const suggested = args.assumed || [];
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState(() => roundsForm(args.rounds));
  const [scheduleAfter, setScheduleAfter] = useState(Boolean(args.schedule_after));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const tag = index => suggested.includes(`interviewers:${index}`) ? <small className="job-suggested">Suggested</small> : null;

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
    setForm(roundsForm(args.rounds));
    setScheduleAfter(Boolean(args.schedule_after));
    setError("");
    setEditing(true);
  }

  function change(index, key, value) {
    setForm(current => current.map((round, i) => (i === index ? { ...round, [key]: value } : round)));
  }

  async function save(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const updated = await apiRequest(`/agent/actions/${action.id}`, { method: "PATCH", body: { args: { rounds: roundsBody(form), schedule_after: scheduleAfter } } });
      onChange(updated);
      setEditing(false);
    } catch (err) {
      setError(err.message);  // the form stays open so nothing typed is lost
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="agent-action agent-action-proposed agent-job-draft agent-rounds" aria-label="Interview rounds">
      <div className="eyebrow">INTERVIEW ROUNDS · NEEDS YOUR DECISION</div>
      <h3>{args.job_title || "Interview rounds"}</h3>
      {editing ? (
        <form onSubmit={save} aria-label="Edit interview rounds">
          {form.map((round, index) => (
            <fieldset key={index} className="agent-round-edit">
              <legend>Round {index + 1}</legend>
              <label>Name<input aria-label={`Round ${index + 1} name`} value={round.name} onChange={e => change(index, "name", e.target.value)} required /></label>
              <label>Minutes<input aria-label={`Round ${index + 1} minutes`} type="number" min="15" max="240" value={round.duration_minutes} onChange={e => change(index, "duration_minutes", e.target.value)} required /></label>
              <label>Type<select aria-label={`Round ${index + 1} type`} value={round.interview_type} onChange={e => change(index, "interview_type", e.target.value)}>
                {ROUND_TYPES.map(type => <option key={type} value={type}>{type}</option>)}
              </select></label>
              <label>Interviewers (work emails)<input aria-label={`Round ${index + 1} interviewers`} value={round.interviewers} onChange={e => change(index, "interviewers", e.target.value)} /></label>
              {(round.interview_type === "video" || round.interview_type === "onsite") &&
                <label>Link or location<input aria-label={`Round ${index + 1} location`} value={round.location} onChange={e => change(index, "location", e.target.value)} required /></label>}
              {form.length > 1 && <button type="button" className="button button-quiet danger-text" disabled={busy} onClick={() => setForm(current => current.filter((_, i) => i !== index))}>Remove round</button>}
            </fieldset>
          ))}
          {form.length < 6 && <button type="button" className="button button-quiet" disabled={busy}
            onClick={() => setForm(current => [...current, { name: "", interview_type: "technical", duration_minutes: "60", interviewers: "", location: "", requires_hr: false }])}>Add round</button>}
          <label className="agent-round-check"><input type="checkbox" checked={scheduleAfter} onChange={e => setScheduleAfter(e.target.checked)} /> Prepare the first round's schedule after Accept</label>
          {error && <small className="agent-action-error">{error}</small>}
          <div className="form-actions">
            <button type="button" className="button button-quiet" disabled={busy} onClick={() => setEditing(false)}>Discard edits</button>
            <button className="button button-primary" disabled={busy}>{busy ? "Saving…" : "Save changes"}</button>
          </div>
        </form>
      ) : <>
        <ol className="agent-rounds-list">
          {args.rounds.map((round, index) => (
            <li key={`${round.name}-${index}`}>
              <strong>{round.name}</strong> · {round.duration_minutes} min · {round.interview_type}{round.requires_hr ? " · HR" : ""}
              <div>Interviewers {tag(index)}: {round.interviewers?.length ? round.interviewers.join(", ") : <span className="agent-action-error">none yet: press Edit</span>}</div>
              {round.location && <div>Where: {round.location}</div>}
            </li>
          ))}
        </ol>
        {args.rounds.length > 1 && <small className="muted">Each round needs a pass in the one before it.</small>}
        {args.notes?.length > 0 && <ul className="agent-rounds-notes">{args.notes.map(note => <li key={note}>{note}</li>)}</ul>}
        {args.schedule_after && <p className="muted">After Accept, the {args.rounds[0]?.name} schedule is prepared for you to review. Nothing is booked until you confirm it.</p>}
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

/** The schedule prepared when HR accepted the rounds: loaded from the plan, so it shows what is booked now. */
function ActionPlan({ planId }) {
  const [plan, setPlan] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    apiRequest(`/interviews/scheduling-plans/${planId}`).then(loaded => { if (live) setPlan(loaded); })
      .catch(err => { if (live) setError(err.message); });
    return () => { live = false; };
  }, [planId]);
  if (error) return <small className="agent-action-error">The prepared schedule couldn't be loaded: {error}</small>;
  return plan ? <PlanCard plan={plan} onChange={setPlan} /> : <small className="muted">Loading the prepared schedule…</small>;
}

/** One proposed change. Nothing happens until the person presses Confirm (Accept for a job draft or interview rounds). */
function ActionCard({ action, onChange }) {
  if (action.status === "proposed" && action.editable && action.args && action.tool === "create_job_draft") {
    return <JobDraftCard action={action} onChange={onChange} />;
  }
  if (action.status === "proposed" && action.editable && action.args && action.tool === "set_interview_rounds") {
    return <RoundsCard action={action} onChange={onChange} />;
  }
  return <>
    <DecisionCard action={action} onChange={onChange} />
    {action.status === "executed" && action.result?.plan_id && <ActionPlan planId={action.result.plan_id} />}
  </>;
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
      {action.status === "executed" && (action.result?.note
        ? <small className="muted">{action.result.note}</small>
        : action.tool === "create_job_draft"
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

const IST_TIME = new Intl.DateTimeFormat("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" });

/** Assistant text with **bold** shown as bold (the model sometimes writes Markdown). Plain text otherwise, never HTML. */
/** **bold** and `code` inside one line. Built from React elements only: never HTML. */
function Inline({ text }) {
  const parts = String(text).split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/g);
  return parts.map((part, index) => {
    if (/^\*\*[^*\n]+\*\*$/.test(part)) return <strong key={index}>{part.slice(2, -2)}</strong>;
    if (/^`[^`\n]+`$/.test(part)) return <code key={index}>{part.slice(1, -1)}</code>;
    return part;
  });
}

const TABLE_ROW = /^\s*\|.*\|\s*$/;
const TABLE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
const BULLET = /^\s*[-*•]\s+(.*)$/;
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;
const HEADING = /^\s*#{1,6}\s+(.*)$/;

function cells(line) {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(cell => cell.trim());
}

function startsBlock(line, next) {
  return (TABLE_ROW.test(line) && TABLE_RULE.test(next || "")) || BULLET.test(line) || NUMBERED.test(line) || HEADING.test(line);
}

/**
 * The assistant's reply: paragraphs, bullet and numbered lists, headings and simple markdown tables (as the AI model
 * writes them), plus **bold** and `code`. Anything else stays plain text.
 */
export function AssistantText({ text }) {
  const lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
  const blocks = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (TABLE_ROW.test(line) && TABLE_RULE.test(lines[index + 1] || "")) {
      const head = cells(line);
      const rows = [];
      index += 2;
      while (index < lines.length && TABLE_ROW.test(lines[index])) rows.push(cells(lines[index++]));
      blocks.push(
        <div className="agent-table" key={blocks.length}>
          <table>
            <thead><tr>{head.map((cell, i) => <th key={i}><Inline text={cell} /></th>)}</tr></thead>
            <tbody>{rows.map((row, r) => <tr key={r}>{head.map((_, i) => <td key={i}><Inline text={row[i] ?? ""} /></td>)}</tr>)}</tbody>
          </table>
        </div>
      );
      continue;
    }
    const listKind = BULLET.test(line) ? BULLET : NUMBERED.test(line) ? NUMBERED : null;
    if (listKind) {
      const items = [];
      while (index < lines.length && listKind.test(lines[index])) items.push(lines[index++].match(listKind)[1]);
      const List = listKind === BULLET ? "ul" : "ol";
      blocks.push(<List className="agent-list" key={blocks.length}>{items.map((item, i) => <li key={i}><Inline text={item} /></li>)}</List>);
      continue;
    }
    if (HEADING.test(line)) {
      blocks.push(<p className="agent-heading" key={blocks.length}><strong><Inline text={line.match(HEADING)[1]} /></strong></p>);
      index += 1;
      continue;
    }
    const paragraph = [];
    while (index < lines.length && lines[index].trim() && (paragraph.length === 0 || !startsBlock(lines[index], lines[index + 1]))) {
      paragraph.push(lines[index++]);
    }
    if (paragraph.length) blocks.push(<p className="agent-paragraph" key={blocks.length}><Inline text={paragraph.join("\n")} /></p>);
    else index += 1;
  }
  return blocks;
}

function storageKey(userId) {
  return userId ? `hrms_assistant_chat:${userId}` : null;
}

function rememberChat(userId, id) {
  const key = storageKey(userId);
  if (!key) return;
  try {
    if (id) localStorage.setItem(key, id); else localStorage.removeItem(key);
  } catch { /* storage off: the history list still works */ }
}

function rememberedChat(userId) {
  const key = storageKey(userId);
  try { return key ? localStorage.getItem(key) : null; } catch { return null; }
}

/** The person's past chats: open one to carry on where it stopped; rename, delete and search. */
function ChatHistory({ items, total, query, onQuery, activeId, loading, error, busy, onOpen, onRename, onDelete, onMore }) {
  const [editing, setEditing] = useState(null);
  const [title, setTitle] = useState("");

  function startRename(item) {
    setEditing(item.id);
    setTitle(item.title);
  }

  async function saveRename(event) {
    event.preventDefault();
    if (title.trim()) await onRename(editing, title.trim());
    setEditing(null);
  }

  return (
    <aside className="agent-history" aria-label="Chat history">
      <div className="eyebrow">CHAT HISTORY</div>
      <input type="search" aria-label="Search chats" placeholder="Search chats" maxLength="100" value={query} onChange={event => onQuery(event.target.value)} />
      {error && <small className="agent-action-error">{error}</small>}
      {!loading && items.length === 0 && <p className="muted">{query ? "No chats match." : "Your chats will be listed here."}</p>}
      <ul className="agent-history-list">
        {items.map(item => (
          <li key={item.id} className={item.id === activeId ? "active" : ""}>
            {editing === item.id ? (
              <form onSubmit={saveRename} className="agent-history-rename">
                <input aria-label="Chat name" maxLength="80" value={title} autoFocus onChange={event => setTitle(event.target.value)}
                  onKeyDown={event => { if (event.key === "Escape") setEditing(null); }} />
                <button className="button button-quiet" disabled={!title.trim()}>Save</button>
              </form>
            ) : (
              <>
                <button type="button" className="agent-history-open" aria-label={`Open chat ${item.title}`} aria-current={item.id === activeId ? "true" : undefined} disabled={busy} onClick={() => onOpen(item.id)}>
                  <span className="agent-history-title">{item.title}</span>
                  <span className="metadata">{specialistLabel(item.specialist)} · {IST_TIME.format(new Date(item.updated_at))}</span>
                </button>
                <span className="agent-history-tools">
                  <button type="button" className="icon-button" aria-label={`Rename ${item.title}`} title="Rename" onClick={() => startRename(item)}>✎</button>
                  <button type="button" className="icon-button" aria-label={`Delete ${item.title}`} title="Delete" onClick={() => onDelete(item)}>×</button>
                </span>
              </>
            )}
          </li>
        ))}
      </ul>
      {loading && <div className="loading-row" role="status"><span className="spinner" />Loading chats…</div>}
      {busy && <small className="muted">Wait for the reply before opening another chat.</small>}
      {!loading && items.length < total && <button type="button" className="button button-quiet" onClick={onMore}>Show older chats</button>}
    </aside>
  );
}

const HISTORY_PAGE = 30;

/** Chat with the HR assistant. Used as a floating panel (employees) and as a page (HR). With ``history`` the person's
 * past chats are listed and the chat they had open comes back after a reload. */
export default function AgentChat({ isHr = false, floating = false, history = false, onClose }) {
  const userId = useAuth()?.user?.id;
  const [messages, setMessages] = useState([]);
  const [conversationId, setConversationId] = useState(null);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [opening, setOpening] = useState(false);
  const [waitText, setWaitText] = useState("Thinking…");
  const [error, setError] = useState("");
  const [chats, setChats] = useState({ items: [], total: 0, page: 1 });
  const [query, setQuery] = useState("");
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [showHistory, setShowHistory] = useState(false);  // floating panel: the list replaces the messages
  const endRef = useRef(null);
  const slowTimer = useRef(null);
  const historyRequest = useRef(0);
  const chatGeneration = useRef(0);  // changes when another chat is opened or a new one started: late answers are dropped

  useEffect(() => { endRef.current?.scrollIntoView?.({ block: "end" }); }, [messages]);
  useEffect(() => () => clearTimeout(slowTimer.current), []);

  const listVisible = history && (!floating || showHistory);

  async function loadHistory(q = query, page = 1) {
    const request = ++historyRequest.current;
    setHistoryLoading(true);
    setHistoryError("");
    try {
      const params = new URLSearchParams({ page: String(page), page_size: String(HISTORY_PAGE) });
      if (q.trim()) params.set("q", q.trim());
      const result = await apiRequest(`/agent/conversations?${params}`);
      if (request !== historyRequest.current) return;  // a newer search has started
      setChats(current => ({ items: page === 1 ? result.items : [...current.items, ...result.items], total: result.total, page }));
    } catch (err) {
      if (request === historyRequest.current) setHistoryError(err.message);
    } finally {
      if (request === historyRequest.current) setHistoryLoading(false);
    }
  }

  // The list: on open, and again (after a short pause) while the person types a search.
  useEffect(() => {
    if (!listVisible) return undefined;
    const timer = setTimeout(() => loadHistory(query), query ? 300 : 0);
    return () => clearTimeout(timer);
  }, [listVisible, query]);  // eslint-disable-line react-hooks/exhaustive-deps

  // Carry on with the chat that was open before a reload or sign-out.
  useEffect(() => {
    if (!history || !userId) return;
    const saved = rememberedChat(userId);
    if (saved) openConversation(saved, { quiet: true });
  }, [history, userId]);  // eslint-disable-line react-hooks/exhaustive-deps

  async function openConversation(id, { quiet = false } = {}) {
    if (sending) return;
    const generation = ++chatGeneration.current;
    setOpening(true);
    setError("");
    try {
      const chat = await apiRequest(`/agent/conversations/${id}`);
      const planIds = chat.messages.flatMap(message => message.plan_ids || []);
      const plans = {};
      // Interview plans are reloaded so their card shows what is booked now; one that can't be read is left out.
      await Promise.all(planIds.map(planId => apiRequest(`/interviews/scheduling-plans/${planId}`)
        .then(plan => { plans[planId] = plan; }).catch(() => {})));
      if (generation !== chatGeneration.current) return;  // another chat was opened meanwhile
      setMessages(chat.messages.map(message => ({
        role: message.role, content: message.content, specialist: message.specialist, consulted: message.consulted || [], actions: message.actions || [],
        plans: (message.plan_ids || []).map(planId => plans[planId]).filter(Boolean)
      })));
      setConversationId(chat.id);
      rememberChat(userId, chat.id);
      setShowHistory(false);
    } catch (err) {
      if (generation !== chatGeneration.current) return;
      if (err.status === 404) rememberChat(userId, null);  // deleted, or older than 90 days
      if (!quiet) setError(err.status === 404 ? "That chat no longer exists." : err.message);
    } finally {
      if (generation === chatGeneration.current) setOpening(false);
    }
  }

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
    const generation = chatGeneration.current;
    setMessages(current => [...current, { role: "user", content: message }]);
    try {
      const result = await apiRequest("/agent/chat", { method: "POST", body: { message, conversation_id: conversationId } });
      if (generation !== chatGeneration.current) return;  // the chat was closed (new chat, deleted) while waiting
      setConversationId(result.conversation_id);
      if (history) {
        rememberChat(userId, result.conversation_id);
        moveToTop(result.conversation_id, message, result.specialist);
      }
      // A reply that returns a proposal again (a job draft after each answer) moves its card to the newest message.
      const returned = new Set((result.actions || []).map(action => action.id));
      setMessages(current => [
        ...current.map(item => (item.actions?.some(action => returned.has(action.id))
          ? { ...item, actions: item.actions.filter(action => !returned.has(action.id)) } : item)),
        { role: "assistant", content: result.reply, actions: result.actions, plans: result.plans || [], mode: result.mode, specialist: result.specialist, consulted: result.consulted || [] }
      ]);
    } catch (err) {
      if (generation === chatGeneration.current) setError(err.message);
    } finally {
      clearTimeout(slowTimer.current);
      setSending(false);
    }
  }

  /** The chat just used goes to the top of the list (a new one is added) without reloading the pages already shown. */
  function moveToTop(id, message, specialist) {
    if (query.trim()) return;  // a search result list stays as it is
    const now = new Date().toISOString();
    setChats(current => {
      const existing = current.items.find(item => item.id === id);
      const row = existing ? { ...existing, specialist, updated_at: now }
        : { id, title: message.slice(0, 80), specialist, created_at: now, updated_at: now };
      return { ...current, items: [row, ...current.items.filter(item => item.id !== id)], total: current.total + (existing ? 0 : 1) };
    });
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
    chatGeneration.current += 1;
    setOpening(false);
    setMessages([]);
    setConversationId(null);
    setError("");
    setShowHistory(false);
    rememberChat(userId, null);
  }

  async function renameChat(id, title) {
    try {
      const updated = await apiRequest(`/agent/conversations/${id}`, { method: "PATCH", body: { title } });
      setChats(current => ({ ...current, items: current.items.map(item => (item.id === id ? { ...item, ...updated } : item)) }));
    } catch (err) {
      setHistoryError(err.message);
    }
  }

  async function deleteChat(item) {
    if (!window.confirm(`Delete the chat "${item.title}"? Changes you confirmed in it stay.`)) return;
    try {
      await apiRequest(`/agent/conversations/${item.id}`, { method: "DELETE" });
      setChats(current => ({ ...current, items: current.items.filter(row => row.id !== item.id), total: Math.max(0, current.total - 1) }));
      if (item.id === conversationId) newChat();
    } catch (err) {
      setHistoryError(err.message);
    }
  }

  const prompts = isHr ? HR_PROMPTS : EMPLOYEE_PROMPTS;
  const list = listVisible && (
    <ChatHistory items={chats.items} total={chats.total} query={query} onQuery={setQuery} activeId={conversationId}
      loading={historyLoading} error={historyError} busy={sending} onOpen={id => openConversation(id)} onRename={renameChat} onDelete={deleteChat}
      onMore={() => loadHistory(query, chats.page + 1)} />
  );
  const chat = (
    <section className={`panel agent-chat${floating ? " assistant-floating-panel" : ""}`} aria-label="HR assistant">
      <div className="panel-heading">
        <div><div className="eyebrow">HR ASSISTANT</div><h2>Ask about {isHr ? "leave, people, hiring and notifications" : "your leave, attendance and pay"}</h2></div>
        <div className="agent-chat-tools">
          {floating && history && (
            <button type="button" className="button button-quiet" aria-pressed={showHistory} onClick={() => setShowHistory(open => !open)}>
              {showHistory ? "Back to chat" : "History"}
            </button>
          )}
          {(messages.length > 0 || conversationId) && <button type="button" className="button button-quiet" onClick={newChat}>New chat</button>}
          {floating && onClose && <button type="button" className="icon-button" aria-label="Close HR assistant" onClick={onClose}>×</button>}
        </div>
      </div>
      {floating && list}
      {!(floating && showHistory) && (
        <div className="agent-messages" aria-live="polite">
          {opening && <div className="loading-row" role="status"><span className="spinner" />Opening the chat…</div>}
          {!opening && messages.length === 0 && (
            <div className="agent-empty">
              <p className="muted">Changes I suggest wait for you to press Confirm.{history ? " Earlier chats are kept in the history for 90 days." : ""}</p>
              <div className="assistant-job-choices">
                {prompts.map(prompt => <button key={prompt} type="button" className="button button-quiet" onClick={() => send(prompt)}>{prompt}</button>)}
              </div>
            </div>
          )}
          {messages.map((item, index) => (
            <div key={index} className={`agent-message agent-message-${item.role}`}>
              {item.role === "assistant" && item.specialist && (
                <span className="agent-specialist">{specialistLabel(item.specialist, item.consulted)}</span>
              )}
              <div className="agent-bubble">{item.role === "assistant" ? <AssistantText text={item.content} /> : item.content}</div>
              {item.actions?.map(action => <ActionCard key={action.id} action={action} onChange={updateAction} />)}
              {item.plans?.map(plan => <PlanCard key={plan.plan_id} plan={plan} onChange={updatePlan} />)}
            </div>
          ))}
          {sending && <div className="loading-row" role="status"><span className="spinner" />{waitText}</div>}
          <div ref={endRef} />
        </div>
      )}
      {error && <p className="alert alert-error">{error}</p>}
      {!(floating && showHistory) && <form className="agent-input" onSubmit={event => { event.preventDefault(); send(input); }}>
        <input aria-label="Message the HR assistant" maxLength="1000" value={input} onChange={event => setInput(event.target.value)}
          placeholder={isHr ? "e.g. Pending leave requests" : "e.g. How many leaves do I have?"} />
        <button className="button button-primary" disabled={sending || opening || !input.trim()}>Send</button>
      </form>}
    </section>
  );
  if (!history || floating) return chat;
  return <div className="agent-workspace">{list}{chat}</div>;
}
