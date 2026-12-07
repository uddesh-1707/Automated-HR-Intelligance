import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { apiRequest } from "../services/api";
import { useAuth } from "../context/AuthContext";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import { BalanceCards, RequestsTable } from "../components/LeaveTables";
import { todayIst } from "../services/attendanceOptions";
import { LEAVE_STATUSES, formatBalance, formatLeaveDates } from "../services/leaveOptions";

const VIEWS = [["requests", "Requests"], ["balances", "Balances"], ["types", "Leave types"]];

export default function LeavePage() {
  const [params, setParams] = useSearchParams();
  const view = VIEWS.some(([key]) => key === params.get("view")) ? params.get("view") : "requests";
  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">LEAVE MANAGEMENT</div>
          <h1>Leave<span className="heading-period">.</span></h1>
          <p className="muted">Employees apply from self-service. Their manager or an administrator approves; nobody approves their own leave. Approved leave shows up in attendance, and unpaid leave counts as loss of pay.</p>
        </div>
      </div>
      <div className="view-tabs" role="tablist" aria-label="Leave views">
        {VIEWS.map(([key, text]) => (
          <button key={key} role="tab" aria-selected={view === key} className={view === key ? "selected" : ""} onClick={() => setParams({ view: key })}>{text}</button>
        ))}
      </div>
      {view === "requests" && <Requests />}
      {view === "balances" && <Balances />}
      {view === "types" && <LeaveTypes />}
    </div>
  );
}

function Requests() {
  const toast = useToast();
  const [status, setStatus] = useState("pending");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const [notes, setNotes] = useState({});
  const [error, setError] = useState("");

  const load = useCallback(() => {
    const params = new URLSearchParams({ page: String(page), page_size: "25" });
    if (status) params.set("status", status);
    if (q.trim()) params.set("q", q.trim());
    apiRequest(`/leave/requests?${params}`).then(setData).catch(err => setError(err.message));
  }, [status, q, page]);
  useEffect(() => {
    const timer = window.setTimeout(load, 250);
    return () => window.clearTimeout(timer);
  }, [load]);

  async function decide(item, decision) {
    try {
      await apiRequest(`/leave/requests/${item.id}/decision`, { method: "POST", body: { decision, note: notes[item.id] || null } });
      toast.success(`${item.employee.full_name}'s ${item.leave_type.code} ${decision === "approve" ? "approved" : "rejected"}.`);
      setNotes(current => ({ ...current, [item.id]: "" }));
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  async function cancel(item) {
    const reason = window.prompt(`Cancel ${item.employee.full_name}'s ${item.leave_type.name} (${formatLeaveDates(item)})? Give a reason:`);
    if (reason === null) return;
    try {
      await apiRequest(`/leave/requests/${item.id}/cancel`, { method: "POST", body: { reason } });
      toast.success("Leave cancelled.");
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  return (
    <section className="panel list-panel">
      <ErrorMessage>{error}</ErrorMessage>
      <div className="list-toolbar">
        <div className="view-tabs" role="tablist" aria-label="Request status">
          {LEAVE_STATUSES.map(([key, text]) => (
            <button key={key} role="tab" aria-selected={status === key} className={status === key ? "selected" : ""} onClick={() => { setStatus(key); setPage(1); }}>{text} <span className="count-pill">{data?.counts?.[key] ?? 0}</span></button>
          ))}
          <button role="tab" aria-selected={status === ""} className={status === "" ? "selected" : ""} onClick={() => { setStatus(""); setPage(1); }}>All</button>
        </div>
        <form className="search-box" onSubmit={e => e.preventDefault()}><span>⌕</span><input aria-label="Search employees" placeholder="Search people" value={q} onChange={e => { setQ(e.target.value); setPage(1); }} /></form>
      </div>
      {!data ? <div className="loading-row"><span className="spinner" />Loading requests…</div> : data.items.length === 0 ? (
        <EmptyState title={status === "pending" ? "Nothing waiting for approval" : "No requests"}>{status === "pending" ? "New leave requests will appear here." : "Try another status or search."}</EmptyState>
      ) : (
        <RequestsTable
          requests={data.items}
          showEmployee
          renderActions={item => item.status === "pending" && item.can_decide ? (
            <div className="decision-row">
              <input aria-label={`Note for ${item.employee.full_name}`} placeholder="Note (required to reject)" value={notes[item.id] || ""} onChange={e => setNotes({ ...notes, [item.id]: e.target.value })} />
              <button className="button button-primary button-small" onClick={() => decide(item, "approve")}>Approve</button>
              <button className="button button-quiet button-small" onClick={() => decide(item, "reject")}>Reject</button>
            </div>
          ) : (
            <>
              {item.status === "pending" && <small className="muted">Waiting for the manager or an administrator</small>}
              {item.can_cancel && <button className="text-link danger-text" onClick={() => cancel(item)}>Cancel</button>}
            </>
          )}
        />
      )}
      {pages > 1 && (
        <div className="pagination">
          <button className="button button-quiet button-small" disabled={page <= 1} onClick={() => setPage(page - 1)}>← Previous</button>
          <span>Page {page} of {pages}</span>
          <button className="button button-quiet button-small" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next →</button>
        </div>
      )}
    </section>
  );
}

function Balances() {
  const toast = useToast();
  const { user } = useAuth();
  const isAdmin = user?.role === "admin"; // balance adjustments change pay, so they are admin-only
  const [year, setYear] = useState(Number(todayIst().slice(0, 4)));
  const [employees, setEmployees] = useState([]);
  const [employeeId, setEmployeeId] = useState("");
  const [types, setTypes] = useState([]);
  const [balances, setBalances] = useState(null);
  const [adjustment, setAdjustment] = useState({ leave_type_id: "", days: "", reason: "" });
  const [error, setError] = useState("");

  useEffect(() => {
    apiRequest("/employees?page_size=100").then(result => setEmployees(result.items)).catch(err => setError(err.message));
    apiRequest("/leave/types").then(setTypes).catch(err => setError(err.message));
  }, []);
  useEffect(() => {
    setBalances(null);
    if (employeeId) apiRequest(`/leave/employees/${employeeId}/balances?year=${year}`).then(setBalances).catch(err => setError(err.message));
  }, [employeeId, year]);

  async function adjust(event) {
    event.preventDefault();
    try {
      const updated = await apiRequest(`/leave/employees/${employeeId}/adjustments`, {
        method: "POST", body: { ...adjustment, days: Number(adjustment.days), year }
      });
      setBalances(updated);
      setAdjustment({ leave_type_id: "", days: "", reason: "" });
      toast.success("Balance adjusted.");
    } catch (err) {
      toast.error(err.message);
    }
  }

  const person = employees.find(item => item.id === employeeId);
  return (
    <div>
      <ErrorMessage>{error}</ErrorMessage>
      <section className="panel">
        <div className="list-toolbar">
          <div><h2>Leave balances</h2><p className="muted">Yearly quotas are pro-rated in the year someone joins.</p></div>
          <div className="filters">
            <select aria-label="Employee" value={employeeId} onChange={e => setEmployeeId(e.target.value)}>
              <option value="">Choose an employee</option>
              {employees.map(item => <option key={item.id} value={item.id}>{item.full_name} · {item.employee_code}</option>)}
            </select>
            <select aria-label="Year" value={year} onChange={e => setYear(Number(e.target.value))}>
              {[year - 1, year, year + 1].filter((v, i, all) => all.indexOf(v) === i).map(value => <option key={value} value={value}>{value}</option>)}
            </select>
          </div>
        </div>
        {!employeeId ? <EmptyState title="Choose an employee">Their balances for the year will appear here.</EmptyState> : !balances ? <div className="loading-row"><span className="spinner" />Loading…</div> : (
          <>
            <p className="muted">{person?.full_name} · joined {person?.date_of_joining} · <Link className="text-link" to={`/attendance/${employeeId}`}>attendance</Link></p>
            <BalanceCards balances={balances} />
            {!isAdmin ? <p className="muted">Only administrators can adjust balances, because adjustments affect pay.</p> : (
            <form className="holiday-form adjustment-form" onSubmit={adjust} aria-label="Adjust balance">
              <select required aria-label="Leave type to adjust" value={adjustment.leave_type_id} onChange={e => setAdjustment({ ...adjustment, leave_type_id: e.target.value })}>
                <option value="">Leave type</option>
                {types.filter(item => item.annual_quota !== null).map(item => <option key={item.id} value={item.id}>{item.code} · {item.name}</option>)}
              </select>
              <input required type="number" step="0.5" aria-label="Days to add or remove" placeholder="+2 or -1" value={adjustment.days} onChange={e => setAdjustment({ ...adjustment, days: e.target.value })} />
              <input required minLength="3" maxLength="500" aria-label="Reason for adjustment" placeholder="Reason, e.g. carried forward from last year" value={adjustment.reason} onChange={e => setAdjustment({ ...adjustment, reason: e.target.value })} />
              <button className="button button-primary button-small">Adjust</button>
            </form>
            )}
          </>
        )}
      </section>
    </div>
  );
}

const NEW_TYPE = { code: "", name: "", annual_quota: "", paid: true, allow_half_day: true, counts_all_days: false };

function LeaveTypes() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const toast = useToast();
  const [types, setTypes] = useState([]);
  const [draft, setDraft] = useState(NEW_TYPE);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    apiRequest("/leave/types?include_inactive=true").then(setTypes).catch(err => setError(err.message));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function update(item, changes) {
    try {
      await apiRequest(`/leave/types/${item.id}`, { method: "PATCH", body: changes });
      toast.success(`${item.name} updated.`);
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  async function create(event) {
    event.preventDefault();
    try {
      await apiRequest("/leave/types", { method: "POST", body: { ...draft, annual_quota: draft.annual_quota === "" ? null : Number(draft.annual_quota) } });
      toast.success(`${draft.name} added.`);
      setDraft(NEW_TYPE);
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  return (
    <section className="panel list-panel">
      <ErrorMessage>{error}</ErrorMessage>
      <div className="list-toolbar"><div><h2>Leave types <span className="count-pill">{types.length}</span></h2><p className="muted">{isAdmin ? "Changes apply to balances straight away." : "Only administrators can change leave types."}</p></div></div>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Code</th><th>Name</th><th>Days per year</th><th>Paid</th><th>Half days</th><th>Counts weekends & holidays</th><th>Active</th></tr></thead>
          <tbody>
            {types.map(item => (
              <tr key={item.id}>
                <td><b>{item.code}</b></td>
                <td>{item.name}</td>
                <td>{isAdmin ? (
                  <input key={`${item.id}-${item.annual_quota}`} className="quota-input" type="number" min="0" step="0.5" aria-label={`${item.name} days per year`} defaultValue={item.annual_quota ?? ""} placeholder="No limit"
                    onBlur={e => { const value = e.target.value === "" ? null : Number(e.target.value); if (value !== item.annual_quota) update(item, { annual_quota: value }); }} />
                ) : formatBalance(item.annual_quota)}</td>
                {["paid", "allow_half_day", "counts_all_days", "active"].map(field => (
                  <td key={field}><input type="checkbox" aria-label={`${item.name} ${field.replaceAll("_", " ")}`} checked={item[field]} disabled={!isAdmin} onChange={e => update(item, { [field]: e.target.checked })} /></td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {isAdmin && (
        <form className="type-form" onSubmit={create} aria-label="Add leave type">
          <input required pattern="[A-Za-z]{2,6}" aria-label="Code" placeholder="Code, e.g. CO" value={draft.code} onChange={e => setDraft({ ...draft, code: e.target.value })} />
          <input required minLength="2" maxLength="80" aria-label="Name" placeholder="Name, e.g. Compensatory Off" value={draft.name} onChange={e => setDraft({ ...draft, name: e.target.value })} />
          <input type="number" min="0" step="0.5" aria-label="Days per year" placeholder="Days/year (blank = no limit)" value={draft.annual_quota} onChange={e => setDraft({ ...draft, annual_quota: e.target.value })} />
          <label className="inline-check"><input type="checkbox" checked={draft.paid} onChange={e => setDraft({ ...draft, paid: e.target.checked })} /> Paid</label>
          <label className="inline-check"><input type="checkbox" checked={draft.allow_half_day} onChange={e => setDraft({ ...draft, allow_half_day: e.target.checked })} /> Half days</label>
          <button className="button button-primary button-small">Add type</button>
        </form>
      )}
    </section>
  );
}
