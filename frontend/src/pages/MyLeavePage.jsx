import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import { todayIst } from "../services/attendanceOptions";
import { BalanceCards, DelegationTable, RequestsTable } from "../components/LeaveTables";
import { HALF_DAYS, formatDayCount, formatLeaveDates } from "../services/leaveOptions";

const EMPTY_FORM = { leave_type_id: "", start_date: "", end_date: "", half_day: "", reason: "" };
const EMPTY_DELEGATION = { delegate_employee_id: "", start_date: "", end_date: "", note: "" };

export default function MyLeavePage() {
  const toast = useToast();
  const year = Number(todayIst().slice(0, 4));
  const [types, setTypes] = useState([]);
  const [balances, setBalances] = useState([]);
  const [requests, setRequests] = useState([]);
  const [team, setTeam] = useState([]);
  const [isManager, setIsManager] = useState(false);
  const [profile, setProfile] = useState(null);
  const [delegations, setDelegations] = useState([]);
  const [delegation, setDelegation] = useState(EMPTY_DELEGATION);
  const [colleagues, setColleagues] = useState([]);
  const [form, setForm] = useState(EMPTY_FORM);
  const [quote, setQuote] = useState(null);
  const [notes, setNotes] = useState({});
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  const load = useCallback(() => {
    Promise.all([
      apiRequest(`/me/leave/balances?year=${year}`),
      apiRequest(`/me/leave/requests?year=${year}&page_size=100`),
      apiRequest("/me/profile")
    ])
      .then(([balanceList, requestList, me]) => {
        setBalances(balanceList);
        setRequests(requestList.items);
        setProfile(me);
        setIsManager(me.direct_report_count > 0);
        if (me.direct_report_count > 0) apiRequest("/me/leave/delegates").then(setColleagues).catch(() => setColleagues([]));
        // Everyone loads the queue: a colleague handling someone's approvals (delegation) has no reports of their own.
        apiRequest("/me/leave/team-requests?status=pending&page_size=100").then(result => setTeam(result.items)).catch(() => setTeam([]));
        apiRequest("/me/leave/delegations").then(setDelegations).catch(() => setDelegations([]));
      })
      .catch(err => setError(err.message));
  }, [year]);

  useEffect(() => {
    apiRequest("/me/leave/types").then(setTypes).catch(err => setError(err.message));
    load();
  }, [load]);

  const selectedType = types.find(item => item.id === form.leave_type_id);
  const singleDay = form.start_date && (!form.end_date || form.end_date === form.start_date);

  useEffect(() => {
    setQuote(null);
    if (!form.leave_type_id || !form.start_date) return;
    const end = form.end_date || form.start_date;
    if (end < form.start_date) return;
    const params = new URLSearchParams({ leave_type_id: form.leave_type_id, from: form.start_date, to: end });
    if (form.half_day && singleDay) params.set("half_day", form.half_day);
    apiRequest(`/me/leave/quote?${params}`).then(setQuote).catch(() => setQuote(null));
  }, [form.leave_type_id, form.start_date, form.end_date, form.half_day, singleDay]);

  function change(event) {
    const { name, value } = event.target;
    setForm(current => {
      const next = { ...current, [name]: value };
      if (name === "start_date" && (!current.end_date || current.end_date < value)) next.end_date = value;
      if ((name === "start_date" || name === "end_date") && next.start_date !== next.end_date) next.half_day = "";
      return next;
    });
  }

  async function apply(event) {
    event.preventDefault();
    setSaving(true);
    try {
      const created = await apiRequest("/me/leave/requests", {
        method: "POST",
        body: { ...form, end_date: form.end_date || form.start_date, half_day: form.half_day || null }
      });
      toast.success(`${created.leave_type.name} requested for ${formatDayCount(created.days)}.${created.waiting_for ? ` Waiting for ${created.waiting_for}.` : ""}`);
      setForm(EMPTY_FORM);
      load();
    } catch (err) {
      toast.error(err.message);
    } finally {
      setSaving(false);
    }
  }

  async function cancel(item) {
    if (!window.confirm(`Cancel your ${item.leave_type.name} for ${formatLeaveDates(item)}?`)) return;
    try {
      await apiRequest(`/me/leave/requests/${item.id}/cancel`, { method: "POST", body: {} });
      toast.success("Leave cancelled.");
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  async function delegate(event) {
    event.preventDefault();
    try {
      await apiRequest("/me/leave/delegations", { method: "POST", body: { ...delegation, note: delegation.note || null } });
      toast.success("Your approvals are handed over for those dates.");
      setDelegation(EMPTY_DELEGATION);
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  async function endDelegation(item) {
    try {
      await apiRequest(`/me/leave/delegations/${item.id}/revoke`, { method: "POST" });
      toast.success("Delegation ended.");
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  async function decide(item, decision) {
    try {
      await apiRequest(`/me/leave/team-requests/${item.id}/decision`, { method: "POST", body: { decision, note: notes[item.id] || null } });
      toast.success(`${item.employee.full_name}'s leave ${decision === "approve" ? "approved" : "rejected"}.`);
      setNotes(current => ({ ...current, [item.id]: "" }));
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">MY LEAVE · {year}</div>
          <h1>Leave<span className="heading-period">.</span></h1>
          <p className="muted">Apply for leave, track approvals and see what you have left this year. Weekly offs and holidays are never deducted.</p>
        </div>
      </div>
      <ErrorMessage>{error}</ErrorMessage>
      <BalanceCards balances={balances} />

      <div className="detail-grid">
        <section className="panel list-panel">
          <div className="panel-heading"><div><div className="eyebrow">HISTORY</div><h2>My requests <span className="count-pill">{requests.length}</span></h2></div></div>
          {requests.length === 0 ? <EmptyState title="No leave requests yet">Use the form to apply for your first leave.</EmptyState> : <RequestsTable requests={requests} onCancel={cancel} />}
        </section>

        <aside className="detail-side">
          <section className="panel side-card">
            <div className="eyebrow">APPLY FOR LEAVE</div>
            <form className="stack-form" onSubmit={apply}>
              <label>Leave type
                <select required name="leave_type_id" value={form.leave_type_id} onChange={change}>
                  <option value="">Choose a type</option>
                  {types.map(item => <option key={item.id} value={item.id}>{item.name} ({item.code}){item.paid ? "" : " · unpaid"}</option>)}
                </select>
              </label>
              <div className="form-grid">
                <label>From<input required type="date" name="start_date" value={form.start_date} onChange={change} /></label>
                <label>To<input required type="date" name="end_date" min={form.start_date || undefined} value={form.end_date} onChange={change} /></label>
              </div>
              {singleDay && selectedType?.allow_half_day && (
                <label>Duration
                  <select name="half_day" value={form.half_day} onChange={change}>
                    <option value="">Full day</option>
                    {Object.entries(HALF_DAYS).map(([value, text]) => <option key={value} value={value}>{text} only</option>)}
                  </select>
                </label>
              )}
              {quote && (
                <div className="leave-quote" role="status">
                  <b>{formatDayCount(quote.days)}</b> will be deducted{selectedType && !selectedType.paid ? " (unpaid: counts as loss of pay)" : ""}.
                  {quote.skipped.length > 0 && <small>Not counted: {quote.skipped.join(", ")}</small>}
                </div>
              )}
              <label>Reason<textarea required minLength="3" maxLength="1000" rows="3" name="reason" value={form.reason} onChange={change} placeholder="e.g. Family function in Pune" /></label>
              <button className="button button-primary" disabled={saving || quote?.days === 0}>{saving ? "Sending…" : "Apply"}</button>
            </form>
          </section>
        </aside>
      </div>

      {(isManager || team.length > 0) && (
        <section className="panel list-panel">
          <div className="panel-heading"><div><div className="eyebrow">MY TEAM</div><h2>Waiting for your approval <span className="count-pill">{team.length}</span></h2><p className="muted">Requests waiting for you: your direct reports, later levels you approve at, and anyone whose approvals were handed to you. A note is required to reject. If you don't answer in time, the request moves on to the next level or HR.</p></div></div>
          {team.length === 0 ? <EmptyState title="Nothing waiting">New leave requests from your direct reports will appear here.</EmptyState> : (
            <RequestsTable
              requests={team}
              showEmployee
              renderActions={item => item.status === "pending" && item.can_decide && (
                <div className="decision-row">
                  {item.decide_as === "delegate" && <small className="override-hint">On behalf of {item.on_behalf_of}</small>}
                  <input aria-label={`Note for ${item.employee.full_name}`} placeholder="Note (required to reject)" value={notes[item.id] || ""} onChange={e => setNotes({ ...notes, [item.id]: e.target.value })} />
                  <button className="button button-primary button-small" onClick={() => decide(item, "approve")}>Approve</button>
                  <button className="button button-quiet button-small" onClick={() => decide(item, "reject")}>Reject</button>
                </div>
              )}
            />
          )}
        </section>
      )}

      {(isManager || delegations.length > 0) && (
        <section className="panel list-panel">
          <div className="panel-heading"><div><div className="eyebrow">AWAY?</div><h2>Hand over my approvals</h2><p className="muted">Choose a colleague to approve your team's leave while you're away. They decide on your behalf, and the request records both of you.</p></div></div>
          {isManager && (
            <form className="type-form" onSubmit={delegate} aria-label="Hand over my approvals">
              <select required aria-label="Colleague" value={delegation.delegate_employee_id} onChange={e => setDelegation({ ...delegation, delegate_employee_id: e.target.value })}>
                <option value="">Colleague</option>
                {colleagues.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
              <input required type="date" aria-label="From" min={todayIst()} value={delegation.start_date} onChange={e => setDelegation({ ...delegation, start_date: e.target.value })} />
              <input required type="date" aria-label="To" min={delegation.start_date || todayIst()} value={delegation.end_date} onChange={e => setDelegation({ ...delegation, end_date: e.target.value })} />
              <input maxLength="300" aria-label="Note" placeholder="Note (optional)" value={delegation.note} onChange={e => setDelegation({ ...delegation, note: e.target.value })} />
              <button className="button button-primary button-small">Hand over</button>
            </form>
          )}
          {delegations.length > 0 && <DelegationTable items={delegations} onRevoke={endDelegation} canRevoke={item => item.delegator.id === profile?.id} />}
        </section>
      )}
    </div>
  );
}
