import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { apiRequest } from "../services/api";
import { useAuth } from "../context/AuthContext";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import { BalanceCards, DelegationTable, RequestsTable } from "../components/LeaveTables";
import { todayIst } from "../services/attendanceOptions";
import { APPROVAL_CHAINS, LEAVE_STATUSES, chainLabel, formatBalance, formatLeaveDates } from "../services/leaveOptions";

const VIEWS = [["requests", "Requests"], ["balances", "Balances"], ["types", "Leave types & approvals"], ["delegations", "Delegations"]];

export default function LeavePage() {
  const [params, setParams] = useSearchParams();
  const view = VIEWS.some(([key]) => key === params.get("view")) ? params.get("view") : "requests";
  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">LEAVE MANAGEMENT</div>
          <h1>Leave<span className="heading-period">.</span></h1>
          <p className="muted">Employees apply from self-service and their reporting manager decides, then any further level the leave type needs. HR managers and administrators decide what reaches HR (no manager, or not answered in time) and can override any level with a reason, which is audited. Nobody approves their own leave. Approved leave shows up in attendance; unpaid leave counts as loss of pay.</p>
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
      {view === "delegations" && <Delegations />}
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
    if (status === "hr") params.set("waiting_for_hr", "true");
    else if (status) params.set("status", status);
    if (q.trim()) params.set("q", q.trim());
    apiRequest(`/leave/requests?${params}`).then(setData).catch(err => setError(err.message));
  }, [status, q, page]);
  useEffect(() => {
    const timer = window.setTimeout(load, 250);
    return () => window.clearTimeout(timer);
  }, [load]);

  async function decide(item, decision) {
    const needsReason = item.decide_as === "override" || item.status === "rejected";
    if (needsReason && (notes[item.id] || "").trim().length < 3) {
      toast.error(item.status === "rejected" ? "Give a reason for overturning the rejection." : `Give a reason for overriding: it is waiting for ${item.waiting_for}.`);
      return;
    }
    try {
      await apiRequest(`/leave/requests/${item.id}/decision`, { method: "POST", body: { decision, note: notes[item.id] || null } });
      toast.success(`${item.employee.full_name}'s ${item.leave_type.code} ${decision === "approve" ? "approved" : "rejected"}${needsReason ? " (recorded as an HR override)" : ""}.`);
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
          <button role="tab" aria-selected={status === "hr"} className={status === "hr" ? "selected" : ""} onClick={() => { setStatus("hr"); setPage(1); }}>Waiting for HR</button>
          <button role="tab" aria-selected={status === ""} className={status === "" ? "selected" : ""} onClick={() => { setStatus(""); setPage(1); }}>All</button>
        </div>
        <form className="search-box" onSubmit={e => e.preventDefault()}><span>⌕</span><input aria-label="Search employees" placeholder="Search people" value={q} onChange={e => { setQ(e.target.value); setPage(1); }} /></form>
      </div>
      {!data ? <div className="loading-row"><span className="spinner" />Loading requests…</div> : data.items.length === 0 ? (
        <EmptyState title={status === "hr" ? "Nothing is waiting for HR" : status === "pending" ? "Nothing waiting for approval" : "No requests"}>{status === "hr" ? "Requests come here when nobody else in the chain can decide, or a manager didn't answer in time." : status === "pending" ? "New leave requests will appear here." : "Try another status or search."}</EmptyState>
      ) : (
        <RequestsTable
          requests={data.items}
          showEmployee
          renderActions={item => (item.status === "pending" && item.can_decide) || item.can_override ? (
            <div className="decision-row">
              {item.decide_as === "override" && <small className="override-hint">Waits for {item.waiting_for}. Deciding now is an HR override.</small>}
              <input aria-label={`Note for ${item.employee.full_name}`}
                placeholder={item.status === "rejected" ? "Reason for overturning (required)" : item.decide_as === "override" ? "Reason for the override (required)" : "Note (required to reject)"}
                value={notes[item.id] || ""} onChange={e => setNotes({ ...notes, [item.id]: e.target.value })} />
              <button className="button button-primary button-small" onClick={() => decide(item, "approve")}>{item.status === "rejected" ? "Overturn and approve" : item.decide_as === "override" ? "Override: approve" : "Approve"}</button>
              {item.status === "pending" && <button className="button button-quiet button-small" onClick={() => decide(item, "reject")}>{item.decide_as === "override" ? "Override: reject" : "Reject"}</button>}
              {item.can_cancel && <button className="text-link danger-text" onClick={() => cancel(item)}>Cancel</button>}
            </div>
          ) : (
            item.can_cancel && <button className="text-link danger-text" onClick={() => cancel(item)}>Cancel</button>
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

const NEW_TYPE = { code: "", name: "", annual_quota: "", paid: true, allow_half_day: true, counts_all_days: false, approval_chain: ["manager"] };

function LeaveTypes() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const toast = useToast();
  const [types, setTypes] = useState([]);
  const [draft, setDraft] = useState(NEW_TYPE);
  const [error, setError] = useState("");

  const [escalation, setEscalation] = useState(null);

  const load = useCallback(() => {
    apiRequest("/leave/types?include_inactive=true").then(setTypes).catch(err => setError(err.message));
    apiRequest("/leave/settings").then(result => setEscalation(result.escalation_days)).catch(err => setError(err.message));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function saveEscalation(event) {
    event.preventDefault();
    try {
      const saved = await apiRequest("/leave/settings", { method: "PATCH", body: { escalation_days: Number(escalation) } });
      setEscalation(saved.escalation_days);
      toast.success(saved.escalation_days ? `Requests now move on after ${saved.escalation_days} day(s) without an answer.` : "Requests now wait for each approver without moving on.");
    } catch (err) {
      toast.error(err.message);
    }
  }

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
      <div className="list-toolbar"><div><h2>Leave types <span className="count-pill">{types.length}</span></h2><p className="muted">{isAdmin ? "Changes apply to balances straight away. A new approval chain applies to requests made after the change." : "Only administrators can change leave types and approval chains."}</p></div></div>
      <form className="escalation-form" onSubmit={saveEscalation} aria-label="Escalation">
        <label>Move a request on when an approver hasn't answered within
          <input type="number" min="0" max="30" aria-label="Escalation days" disabled={!isAdmin || escalation === null} value={escalation ?? ""} onChange={e => setEscalation(e.target.value)} /> days
        </label>
        <small className="muted">It goes to the next level, and finally to HR. 0 = never. HR, the last level, never moves on.</small>
        {isAdmin && <button className="button button-small">Save</button>}
      </form>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Code</th><th>Name</th><th>Days per year</th><th>Approval chain</th><th>Paid</th><th>Half days</th><th>Counts weekends & holidays</th><th>Active</th></tr></thead>
          <tbody>
            {types.map(item => (
              <tr key={item.id}>
                <td><b>{item.code}</b></td>
                <td>{item.name}</td>
                <td>{isAdmin ? (
                  <input key={`${item.id}-${item.annual_quota}`} className="quota-input" type="number" min="0" step="0.5" aria-label={`${item.name} days per year`} defaultValue={item.annual_quota ?? ""} placeholder="No limit"
                    onBlur={e => { const value = e.target.value === "" ? null : Number(e.target.value); if (value !== item.annual_quota) update(item, { annual_quota: value }); }} />
                ) : formatBalance(item.annual_quota)}</td>
                <td>{isAdmin ? (
                  <select aria-label={`${item.name} approval chain`} value={item.approval_chain.join(",")} onChange={e => update(item, { approval_chain: e.target.value.split(",") })}>
                    {APPROVAL_CHAINS.map(chain => <option key={chain.join(",")} value={chain.join(",")}>{chainLabel(chain)}</option>)}
                  </select>
                ) : chainLabel(item.approval_chain)}</td>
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
          <select aria-label="New type approval chain" value={draft.approval_chain.join(",")} onChange={e => setDraft({ ...draft, approval_chain: e.target.value.split(",") })}>
            {APPROVAL_CHAINS.map(chain => <option key={chain.join(",")} value={chain.join(",")}>{chainLabel(chain)}</option>)}
          </select>
          <button className="button button-primary button-small">Add type</button>
        </form>
      )}
    </section>
  );
}

const NEW_DELEGATION = { delegator_employee_id: "", delegate_employee_id: "", start_date: "", end_date: "", note: "" };

/** Hand an approver's leave approvals to a colleague for a period (for example while they are away). */
function Delegations() {
  const toast = useToast();
  const [items, setItems] = useState(null);
  const [employees, setEmployees] = useState([]);
  const [draft, setDraft] = useState(NEW_DELEGATION);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    apiRequest("/leave/delegations").then(setItems).catch(err => setError(err.message));
  }, []);
  useEffect(() => {
    load();
    apiRequest("/employees?page_size=100").then(result => setEmployees(result.items)).catch(err => setError(err.message));
  }, [load]);

  async function create(event) {
    event.preventDefault();
    try {
      await apiRequest("/leave/delegations", { method: "POST", body: { ...draft, note: draft.note || null } });
      toast.success("Delegation saved. The colleague now sees those approvals in their self-service.");
      setDraft(NEW_DELEGATION);
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  async function revoke(item) {
    try {
      await apiRequest(`/leave/delegations/${item.id}/revoke`, { method: "POST" });
      toast.success("Delegation ended.");
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  const options = employees.map(item => <option key={item.id} value={item.id}>{item.full_name} · {item.employee_code}</option>);
  return (
    <section className="panel list-panel">
      <ErrorMessage>{error}</ErrorMessage>
      <div className="list-toolbar"><div><h2>Delegations <span className="count-pill">{items?.length ?? 0}</span></h2><p className="muted">While a delegation runs, leave requests waiting for the approver also go to the colleague, who decides on their behalf. Managers can set this up themselves in self-service.</p></div></div>
      <form className="type-form" onSubmit={create} aria-label="New delegation">
        <select required aria-label="Approver" value={draft.delegator_employee_id} onChange={e => setDraft({ ...draft, delegator_employee_id: e.target.value })}><option value="">Approver who is away</option>{options}</select>
        <select required aria-label="Colleague" value={draft.delegate_employee_id} onChange={e => setDraft({ ...draft, delegate_employee_id: e.target.value })}><option value="">Colleague who decides instead</option>{options}</select>
        <input required type="date" aria-label="From" value={draft.start_date} min={todayIst()} onChange={e => setDraft({ ...draft, start_date: e.target.value })} />
        <input required type="date" aria-label="To" value={draft.end_date} min={draft.start_date || todayIst()} onChange={e => setDraft({ ...draft, end_date: e.target.value })} />
        <input maxLength="300" aria-label="Note" placeholder="Note (optional)" value={draft.note} onChange={e => setDraft({ ...draft, note: e.target.value })} />
        <button className="button button-primary button-small">Delegate</button>
      </form>
      {!items ? <div className="loading-row"><span className="spinner" />Loading…</div> : items.length === 0 ? (
        <EmptyState title="No delegations">Delegations that are running or scheduled appear here.</EmptyState>
      ) : <DelegationTable items={items} onRevoke={revoke} />}
    </section>
  );
}
