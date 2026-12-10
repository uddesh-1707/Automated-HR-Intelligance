import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { apiRequest } from "../services/api";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import OnboardingChecklist from "../components/OnboardingChecklist";
import { useToast } from "../components/Toast";

const OWNERS = [["new_joiner", "New joiner"], ["hr", "HR"], ["it", "IT"], ["manager", "Manager"]];
const DOCUMENT_TYPES = [["", "No document"], ["PAN", "PAN card"], ["ID_PROOF", "Identity proof"], ["BANK", "Bank proof"],
  ["ADDRESS", "Address proof"], ["EDUCATION", "Education certificate"], ["EXPERIENCE", "Previous employment letter"],
  ["WORK_PERMIT", "Visa or work permit"], ["OTHER", "Other"]];
const longDate = value => new Date(`${value}T00:00:00`).toLocaleDateString(undefined, { dateStyle: "medium" });

/** HR: every new joiner's checklist, and (administrators) the checklist templates. */
export default function OnboardingPage() {
  const auth = useAuth();
  const admin = auth?.user?.role === "admin";
  const [params, setParams] = useSearchParams();
  const view = params.get("view") || "in_progress";
  const employeeId = params.get("employee");
  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">NEW JOINERS</div>
          <h1>Onboarding<span className="heading-period">.</span></h1>
          <p className="muted">A checklist starts when you confirm a hire. Documents tick themselves when you verify them, the account task when the new joiner signs up; managers tick their own tasks.</p>
        </div>
      </div>
      <div className="view-tabs" role="tablist" aria-label="Onboarding views">
        {[["in_progress", "In progress"], ["completed", "Completed"], ["templates", "Checklist templates"]].map(([key, text]) => (
          <button key={key} role="tab" aria-selected={view === key && !employeeId} className={view === key && !employeeId ? "selected" : ""} onClick={() => setParams({ view: key })}>{text}</button>
        ))}
      </div>
      {employeeId ? <Checklist employeeId={employeeId} onBack={() => setParams({ view })} />
        : view === "templates" ? <Templates admin={admin} /> : <OnboardingList status={view} onOpen={id => setParams({ view, employee: id })} />}
    </div>
  );
}

function OnboardingList({ status, onOpen }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    setData(null);
    apiRequest(`/onboarding?status=${status}&page_size=100`).then(setData).catch(err => setError(err.message));
  }, [status]);
  if (error) return <ErrorMessage>{error}</ErrorMessage>;
  if (!data) return <div className="loading-row"><span className="spinner" />Loading checklists…</div>;
  if (!data.items.length) {
    return <EmptyState title={status === "completed" ? "No completed onboarding yet" : "Nobody is being onboarded"}>Confirm a hire from an accepted offer on the candidate's page and their checklist starts here.</EmptyState>;
  }
  return (
    <div className="table-wrap panel">
      <table>
        <thead><tr><th>New joiner</th><th>Joining</th><th>Progress</th><th>Overdue</th><th>Account</th></tr></thead>
        <tbody>{data.items.map(row => (
          <tr key={row.id}>
            <td><button type="button" className="text-link" onClick={() => onOpen(row.employee_id)}>{row.employee_name}</button><span className="metadata">{row.employee_code}{row.designation ? ` · ${row.designation}` : ""}</span></td>
            <td>{longDate(row.joining_date)}</td>
            <td>{row.progress.done} of {row.progress.total}</td>
            <td>{row.overdue ? <span className="badge onb-overdue">{row.overdue} overdue</span> : "—"}</td>
            <td>{row.has_account ? "Signed up" : "Not yet"}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function Checklist({ employeeId, onBack }) {
  const toast = useToast();
  const [checklist, setChecklist] = useState(undefined);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    apiRequest(`/onboarding/employee/${employeeId}`).then(result => setChecklist(result.onboarding)).catch(err => setError(err.message));
  }, [employeeId]);
  useEffect(load, [load]);

  async function act(task, action, body, message) {
    setBusy(true);
    try {
      setChecklist(await apiRequest(`/onboarding/${checklist.id}/tasks/${task.task_id}/${action}`, { method: "POST", body }));
      toast.success(message);
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
    }
  }
  async function start() {
    setBusy(true);
    try {
      setChecklist(await apiRequest("/onboarding", { method: "POST", body: { employee_id: employeeId } }));
      toast.success("Onboarding started.");
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
    }
  }

  if (error) return <ErrorMessage>{error}</ErrorMessage>;
  if (checklist === undefined) return <div className="loading-row"><span className="spinner" />Loading the checklist…</div>;
  if (checklist === null) {
    return (
      <section className="panel">
        <EmptyState title="No onboarding checklist">This employee has no checklist. Start one from the checklist for their department.</EmptyState>
        <div className="offer-actions"><button type="button" className="button button-primary" disabled={busy} onClick={start}>Start onboarding</button><button type="button" className="button button-quiet" onClick={onBack}>Back</button></div>
      </section>
    );
  }
  return (
    <section className="panel" aria-labelledby="onboarding-title">
      <div className="panel-heading"><div>
        <div className="eyebrow">{checklist.template_name?.toUpperCase()} · JOINING {longDate(checklist.joining_date).toUpperCase()}</div>
        <h2 id="onboarding-title">{checklist.employee_name}</h2>
        <p className="muted">{[checklist.designation, checklist.department_name, checklist.manager_name && `reports to ${checklist.manager_name}`].filter(Boolean).join(" · ")}{checklist.has_account ? "" : " · hasn't signed up yet"}</p>
      </div><span className={`badge onb-${checklist.status}`}>{checklist.status.replace("_", " ")}</span></div>
      <OnboardingChecklist
        checklist={checklist} busy={busy}
        onTick={task => act(task, "complete", {}, "Task marked done.")}
        onSkip={task => { const reason = window.prompt(`Skip "${task.title}"? Give a reason:`); if (reason && reason.trim().length >= 3) act(task, "skip", { reason: reason.trim() }, "Task skipped."); }}
        onReopen={task => act(task, "reopen", undefined, "Task reopened.")}
      />
      <div className="offer-actions"><Link className="text-link" to={`/employees/${checklist.employee_id}`}>Employee record and documents →</Link><button type="button" className="button button-quiet" onClick={onBack}>Back to the list</button></div>
    </section>
  );
}

function Templates({ admin }) {
  const toast = useToast();
  const [templates, setTemplates] = useState(null);
  const [departments, setDepartments] = useState([]);
  const [editing, setEditing] = useState(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    apiRequest("/onboarding/templates").then(setTemplates).catch(err => setError(err.message));
  }, []);
  useEffect(() => {
    load();
    apiRequest("/employees/departments").then(setDepartments).catch(() => setDepartments([]));
  }, [load]);

  async function save(event) {
    event.preventDefault();
    const body = { name: editing.name, department_id: editing.department_id || null,
      tasks: editing.tasks.map(task => ({ ...task, due_days: Number(task.due_days) || 0, document_type: task.document_type || null, description: task.description || null })) };
    try {
      await apiRequest(editing.id ? `/onboarding/templates/${editing.id}` : "/onboarding/templates", { method: editing.id ? "PUT" : "POST", body });
      toast.success("Checklist saved. New hires get it from now on; checklists already started don't change.");
      setEditing(null);
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }
  const setTask = (index, change) => setEditing({ ...editing, tasks: editing.tasks.map((task, i) => i === index ? { ...task, ...change } : task) });

  if (error) return <ErrorMessage>{error}</ErrorMessage>;
  if (!templates) return <div className="loading-row"><span className="spinner" />Loading templates…</div>;
  if (editing) {
    return (
      <form className="panel onboarding-template-form" onSubmit={save} aria-label="Checklist template">
        <div className="form-grid">
          <label>Name<input value={editing.name} required minLength={2} maxLength={120} onChange={e => setEditing({ ...editing, name: e.target.value })} /></label>
          <label>Department<select value={editing.department_id || ""} disabled={editing.default} onChange={e => setEditing({ ...editing, department_id: e.target.value })}>
            <option value="">{editing.default ? "Every department (default)" : "Choose a department"}</option>
            {departments.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
          </select></label>
        </div>
        <table className="onboarding-template-tasks"><thead><tr><th>Task</th><th>Owner</th><th>Days from joining</th><th>Document</th><th><span className="sr-only">Remove</span></th></tr></thead>
          <tbody>{editing.tasks.map((task, index) => (
            <tr key={task.task_id || index}>
              <td><input aria-label="Task" value={task.title} required minLength={2} maxLength={160} onChange={e => setTask(index, { title: e.target.value })} /></td>
              <td><select aria-label="Owner" value={task.owner} disabled={task.kind === "account"} onChange={e => setTask(index, { owner: e.target.value })}>{OWNERS.map(([key, text]) => <option key={key} value={key}>{text}</option>)}</select></td>
              <td><input aria-label="Days from joining" type="number" min="-60" max="180" value={task.due_days} onChange={e => setTask(index, { due_days: e.target.value })} /></td>
              <td>{task.kind === "account" ? <span className="metadata">Account set-up</span> : <select aria-label="Document" value={task.document_type || ""} onChange={e => setTask(index, { document_type: e.target.value, owner: e.target.value ? "new_joiner" : task.owner })}>{DOCUMENT_TYPES.map(([key, text]) => <option key={key} value={key}>{text}</option>)}</select>}</td>
              <td><button type="button" className="button button-small button-quiet" onClick={() => setEditing({ ...editing, tasks: editing.tasks.filter((_, i) => i !== index) })}>Remove</button></td>
            </tr>
          ))}</tbody></table>
        <div className="offer-actions">
          <button type="button" className="button button-quiet" onClick={() => setEditing({ ...editing, tasks: [...editing.tasks, { title: "", owner: "hr", due_days: 0, document_type: "", kind: "task" }] })}>Add task</button>
          <button className="button button-primary">Save checklist</button>
          <button type="button" className="button button-quiet" onClick={() => setEditing(null)}>Cancel</button>
        </div>
      </form>
    );
  }
  return (
    <div className="panel">
      <p className="muted">New hires get their department's checklist, or the default one. {admin ? "Changes apply to new checklists only." : "Only administrators change templates."}</p>
      <ul className="onboarding-templates">{templates.map(template => (
        <li key={template.id}><b>{template.name}</b><span className="metadata">{template.default ? "Default, every department" : template.department_name} · {template.tasks.length} tasks</span>
          {admin && <button type="button" className="button button-small button-quiet" onClick={() => setEditing({ ...template, tasks: template.tasks.map(task => ({ ...task, document_type: task.document_type || "" })) })}>Edit</button>}</li>
      ))}</ul>
      {admin && <button type="button" className="button button-quiet" onClick={() => {
        const base = templates.find(template => template.default);
        setEditing({ name: "", department_id: "", default: false, tasks: base.tasks.map(({ task_id, ...task }) => ({ ...task, document_type: task.document_type || "" })) });
      }}>New department checklist</button>}
    </div>
  );
}
