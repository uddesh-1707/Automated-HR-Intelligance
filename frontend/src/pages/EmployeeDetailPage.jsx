import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { apiRequest } from "../services/api";
import { useAuth } from "../context/AuthContext";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import PayrollProfilePanel from "../components/PayrollProfilePanel";
import EmployeeDocumentsPanel from "../components/EmployeeDocumentsPanel";
import InviteLinkCard from "../components/InviteLinkCard";
import { todayIst } from "../services/attendanceOptions";
import { EMPLOYEE_STATUSES, EMPLOYMENT_TYPES, blankToNull, formatDate, formatMoney, label } from "../services/employeeOptions";

const FIELD_LABELS = {
  full_name: "Name", email: "Email", phone: "Phone", department_id: "Department", designation: "Designation",
  manager_id: "Manager", employment_type: "Employment type", work_location: "Work location",
  date_of_joining: "Date of joining", compensation: "Salary", payroll: "Payroll details", status: "Status", date_of_exit: "Exit date"
};
const EDITABLE = ["full_name", "email", "phone", "department_id", "designation", "manager_id", "employment_type", "work_location", "date_of_joining", "status"];

function toForm(employee) {
  const form = {};
  for (const key of EDITABLE) form[key] = employee[key] ?? "";
  form.annual_ctc = employee.compensation?.annual_ctc ?? "";
  form.currency = employee.compensation?.currency ?? "INR";
  return form;
}

export default function EmployeeDetailPage() {
  const { employeeId } = useParams();
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const toast = useToast();
  const [employee, setEmployee] = useState(null);
  const [form, setForm] = useState(null);
  const [history, setHistory] = useState([]);
  const [departments, setDepartments] = useState([]);
  const [managers, setManagers] = useState([]);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [exitForm, setExitForm] = useState(null);

  const load = useCallback(() => {
    setError("");
    Promise.all([
      apiRequest(`/employees/${employeeId}`),
      apiRequest(`/employees/${employeeId}/history`),
      apiRequest("/employees/departments"),
      apiRequest("/employees?page_size=100")
    ])
      .then(([record, changes, departmentList, current]) => {
        setEmployee(record);
        setForm(toForm(record));
        setHistory(changes);
        setDepartments(departmentList);
        setManagers(current.items.filter(item => item.id !== record.id));
      })
      .catch(err => setError(err.message));
  }, [employeeId]);

  useEffect(() => {
    // Another employee opened from this page: never keep the previous person's form or exit draft
    setEmployee(null);
    setForm(null);
    setExitForm(null);
    load();
  }, [load]);

  function change(event) {
    setForm(current => ({ ...current, [event.target.name]: event.target.value }));
  }

  async function save(event) {
    event.preventDefault();
    // Send only what changed, so the history log stays accurate and other edits are not overwritten.
    const original = toForm(employee);
    const body = {};
    for (const key of EDITABLE) {
      if (form[key] !== original[key]) body[key] = ["full_name", "email", "employment_type", "date_of_joining", "status"].includes(key) ? form[key] : blankToNull(form[key]);
    }
    if (isAdmin && (String(form.annual_ctc) !== String(original.annual_ctc) || form.currency !== original.currency)) {
      body.compensation = form.annual_ctc === "" ? null : { annual_ctc: Number(form.annual_ctc), currency: form.currency };
    }
    if (!Object.keys(body).length) {
      toast.info("Nothing to save — no fields changed.");
      return;
    }
    setSaving(true);
    try {
      await apiRequest(`/employees/${employeeId}`, { method: "PATCH", body });
      toast.success("Employee record updated.");
      load();
    } catch (err) {
      toast.error(err.message);
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  async function recordExit(event) {
    event.preventDefault();
    if (!window.confirm(`Record ${employee.full_name}'s exit? The record is kept but can no longer be edited.`)) return;
    try {
      await apiRequest(`/employees/${employeeId}/exit`, { method: "POST", body: exitForm });
      toast.success(`${employee.full_name}'s exit has been recorded.`);
      setExitForm(null);
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  if (error && !employee) return <div><Link className="back-link" to="/employees">← Employees</Link><ErrorMessage>{error}</ErrorMessage></div>;
  if (!employee || !form) return <div className="loading-row"><span className="spinner" />Loading employee…</div>;

  const exited = employee.status === "exited";
  return (
    <div>
      <Link className="back-link" to="/employees">← Employees</Link>
      <div className="detail-heading">
        <div className="candidate-cell">
          <span className="avatar">{employee.full_name[0]?.toUpperCase()}</span>
          <span>
            <h1>{employee.full_name}</h1>
            <small className="muted">{employee.designation || "No designation"} · <span className="mono">{employee.employee_code}</span></small>
          </span>
        </div>
        <div className="detail-head-actions">
          <span className={`badge employee-${employee.status}`}>{label(EMPLOYEE_STATUSES, employee.status)}</span>
          <Link className="button button-quiet" to={`/attendance/${employee.id}`}>Attendance</Link>
          {!exited && !exitForm && <button className="button button-quiet" onClick={() => setExitForm({ date_of_exit: todayIst(), reason: "" })}>Record exit</button>}
        </div>
      </div>
      <ErrorMessage>{error}</ErrorMessage>

      <div className="detail-grid">
        <div>
          {exitForm && (
            <section className="panel exit-panel" aria-label="Record exit">
              <div className="panel-heading"><div><div className="eyebrow">OFFBOARDING</div><h2>Record exit</h2><p className="muted">The employee moves to "Exited". Their record and history are kept.</p></div></div>
              {employee.direct_report_count > 0 && <p className="alert alert-error">This person manages {employee.direct_report_count} current employee(s). Assign them a new manager first.</p>}
              <form className="form-grid" onSubmit={recordExit}>
                <label>Last working day<input required type="date" value={exitForm.date_of_exit} onChange={e => setExitForm({ ...exitForm, date_of_exit: e.target.value })} /></label>
                <label className="full">Reason<textarea required minLength="3" maxLength="1000" rows="3" value={exitForm.reason} onChange={e => setExitForm({ ...exitForm, reason: e.target.value })} placeholder="e.g. Resigned to pursue higher studies" /></label>
                <div className="form-actions full">
                  <button type="button" className="button button-quiet" onClick={() => setExitForm(null)}>Cancel</button>
                  <button className="button button-primary danger-button">Confirm exit</button>
                </div>
              </form>
            </section>
          )}

          <section className="panel detail-form-panel">
            <div className="panel-heading"><div><div className="eyebrow">PROFILE</div><h2>{exited ? "Employee record (read-only)" : "Edit details"}</h2></div></div>
            <form className="form-grid" onSubmit={save}>
              <fieldset disabled={exited} className="form-grid full plain-fieldset">
                <label>Full name<input required name="full_name" maxLength="180" value={form.full_name} onChange={change} /></label>
                <label>Work email<input required type="email" name="email" value={form.email} onChange={change} /></label>
                <label>Phone<input name="phone" maxLength="40" value={form.phone} onChange={change} /></label>
                <label>Designation<input name="designation" maxLength="120" value={form.designation} onChange={change} /></label>
                <label>Department
                  <select name="department_id" value={form.department_id} onChange={change}>
                    <option value="">No department</option>
                    {departments.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
                  </select>
                </label>
                <label>Manager
                  <select name="manager_id" value={form.manager_id} onChange={change}>
                    <option value="">No manager</option>
                    {form.manager_id && !managers.some(item => item.id === form.manager_id) && <option value={form.manager_id}>{employee.manager_name}</option>}
                    {managers.map(item => <option key={item.id} value={item.id}>{item.full_name} · {item.designation || item.employee_code}</option>)}
                  </select>
                </label>
                <label>Employment type
                  <select name="employment_type" value={form.employment_type} onChange={change}>
                    {EMPLOYMENT_TYPES.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
                  </select>
                </label>
                <label>Date of joining<input required type="date" name="date_of_joining" value={form.date_of_joining} onChange={change} /></label>
                <label>Work location<input name="work_location" maxLength="180" value={form.work_location} onChange={change} /></label>
                {!exited && (
                  <label>Status
                    <select name="status" value={form.status} onChange={change}>
                      <option value="active">Active</option>
                      <option value="on_notice">On notice</option>
                    </select>
                  </label>
                )}
                {isAdmin && (
                  <label>Annual salary (CTC) <small>Visible to administrators only</small>
                    <div className="money-input">
                      <select name="currency" value={form.currency} onChange={change} aria-label="Currency"><option>INR</option><option>USD</option><option>EUR</option><option>GBP</option></select>
                      <input type="number" min="0" step="1000" name="annual_ctc" value={form.annual_ctc} onChange={change} aria-label="Annual salary" />
                    </div>
                  </label>
                )}
              </fieldset>
              {!exited && (
                <div className="form-actions full">
                  <button type="button" className="button button-quiet" onClick={() => setForm(toForm(employee))}>Reset</button>
                  <button className="button button-primary" disabled={saving}>{saving ? "Saving…" : "Save changes"}</button>
                </div>
              )}
            </form>
          </section>

          <EmployeeDocumentsPanel employeeId={employee.id} readOnly={exited} />

          {isAdmin && <PayrollProfilePanel employeeId={employee.id} salaryVersion={employee.compensation?.annual_ctc ?? null} />}

          <section className="panel">
            <div className="panel-heading"><div><div className="eyebrow">AUDIT TRAIL</div><h2>Change history <span className="count-pill">{history.length}</span></h2></div></div>
            {history.length === 0 ? (
              <EmptyState title="No changes yet">Edits to this record will be listed here with who made them.</EmptyState>
            ) : (
              <ol className="history-list">
                {history.map(item => (
                  <li key={item.id}>
                    <b>{FIELD_LABELS[item.field] || item.field}</b>
                    <span>{item.previous_value ?? "—"} <i>→</i> {item.new_value ?? "—"}</span>
                    <small>{item.changed_by || "System"} · {new Date(item.created_at).toLocaleString()}</small>
                  </li>
                ))}
              </ol>
            )}
          </section>
        </div>

        <aside className="detail-side">
          <section className="panel side-card">
            <div className="eyebrow">SUMMARY</div>
            <div className="side-divider" />
            {[
              ["Employee code", employee.employee_code],
              ["Department", employee.department_name || "—"],
              ["Manager", employee.manager_id ? <Link className="text-link" to={`/employees/${employee.manager_id}`}>{employee.manager_name}</Link> : "—"],
              ["Direct reports", employee.direct_report_count],
              ["Type", label(EMPLOYMENT_TYPES, employee.employment_type)],
              ["Joined", formatDate(employee.date_of_joining)],
              ["Location", employee.work_location || "—"],
              ["Salary", employee.compensation_visible ? formatMoney(employee.compensation) : "Restricted"],
              ...(exited ? [["Exit date", formatDate(employee.date_of_exit)], ["Exit reason", employee.exit_reason]] : [])
            ].map(([name, value]) => <div className="metadata" key={name}><span>{name}</span><b>{value}</b></div>)}
          </section>
          <SelfServiceAccess employee={employee} isAdmin={isAdmin} />
        </aside>
      </div>
    </div>
  );
}

const RESET_STATUS = { pending: "Link not used yet", used: "Password changed", replaced: "Replaced by a newer link", expired: "Link expired", cancelled: "Closed: account deactivated" };
const RESET_DATE = new Intl.DateTimeFormat("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" });

// Admins only: a one-time link for the employee to choose a new password. Nobody else sees or sets the password, and
// once it's changed the employee is signed out everywhere. The current password keeps working until the link is used.
function PasswordReset({ employee }) {
  const toast = useToast();
  const [latest, setLatest] = useState(null);
  const [created, setCreated] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setCreated(null);
    setLatest(null);
    let current = true;
    apiRequest(`/employees/${employee.id}/password-reset`)
      .then(result => { if (current) setLatest(result); })
      .catch(() => { if (current) setLatest(null); });
    return () => { current = false; };
  }, [employee.id]);

  async function reset() {
    const again = latest?.status === "pending" ? " The earlier link will stop working." : "";
    if (!window.confirm(`Create a password reset link for ${employee.email}?${again} Their current password keeps working until they use it.`)) return;
    setBusy(true);
    try {
      const result = await apiRequest(`/employees/${employee.id}/password-reset`, { method: "POST" });
      setCreated(result);
      setLatest(result);
      toast.success(result.emailed ? `Reset link emailed to ${result.email}.` : "Reset link created. Copy it and send it to the employee.");
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="password-reset">
      {latest && (
        <div className="metadata">
          <span>Last reset link</span>
          <b>{RESET_STATUS[latest.status] || latest.status} · {RESET_DATE.format(new Date(latest.used_at || latest.created_at))}</b>
        </div>
      )}
      <button type="button" className="button button-small" disabled={busy} onClick={reset}>
        {busy ? "Creating…" : "Reset password"}
      </button>
      {created && <InviteLinkCard invite={created} kind="reset" />}
    </div>
  );
}

const INVITE_STATUS = { pending: "Invitation sent", used: "Joined", revoked: "Replaced by a newer link", expired: "Invitation expired" };

// Whether this person can sign in to self-service, and a way for HR to invite them. Knowing someone's work email
// isn't enough to claim their account: they need this link, or to verify the email themselves when signing up.
function SelfServiceAccess({ employee, isAdmin }) {
  const toast = useToast();
  const [latest, setLatest] = useState(null);
  const [created, setCreated] = useState(null);
  const [busy, setBusy] = useState(false);
  const canInvite = !employee.has_account && employee.status !== "exited";

  useEffect(() => {
    setCreated(null);
    setLatest(null);
    if (!canInvite) return undefined;
    let current = true;
    apiRequest(`/employees/${employee.id}/invite`)
      .then(result => { if (current) setLatest(result); })
      .catch(() => { if (current) setLatest(null); });
    return () => { current = false; };
  }, [employee.id, canInvite]);

  async function invite() {
    setBusy(true);
    try {
      const result = await apiRequest(`/employees/${employee.id}/invite`, { method: "POST" });
      setCreated(result);
      setLatest(result);
      toast.success(result.emailed ? `Invitation emailed to ${result.email}.` : "Invitation created. Copy the link and send it.");
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel side-card" aria-label="Self-service access">
      <div className="eyebrow">SELF-SERVICE</div>
      <div className="side-divider" />
      {employee.has_account ? (
        <>
          <p className="muted">Has an account and signs in with {employee.email}.</p>
          {isAdmin && employee.status !== "exited" && <PasswordReset employee={employee} />}
        </>
      )
        : employee.status === "exited" ? <p className="muted">No account. People who have left can't be invited.</p>
        : (
          <>
            <p className="muted">No account yet. Send a one-time signup link to {employee.email}.</p>
            {latest && <div className="metadata"><span>Last invitation</span><b>{INVITE_STATUS[latest.status] || latest.status}</b></div>}
            <button type="button" className="button button-small" disabled={busy} onClick={invite}>
              {busy ? "Sending…" : latest?.status === "pending" ? "Send a new link" : "Invite to self-service"}
            </button>
            {created && <InviteLinkCard invite={created} />}
          </>
        )}
    </section>
  );
}
