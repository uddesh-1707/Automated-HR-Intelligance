import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { apiRequest } from "../services/api";
import { downloadFile } from "../services/download";
import InviteLinkCard from "./InviteLinkCard";
import { useToast } from "./Toast";

const FIELDS = ["position_title", "department", "location", "employment_type", "joining_date", "valid_days", "notes"];
const PAY = ["annual_ctc", "pf_applicable"];
const WITHDRAWABLE = ["draft", "pending_approval", "approved", "sent", "declined", "expired"];
const REVISABLE = ["approved", "sent", "declined", "expired"];
const ACTIONS = {
  created: "Created", prepared_automatically: "Prepared automatically after the last round", edited: "Edited",
  submitted: "Sent for approval", sent_back: "Sent back", approved: "Approved", sent: "Sent to the candidate",
  resent: "Sent again with a new link", revised: "Revised", withdrawn: "Withdrawn", accepted: "Accepted by the candidate",
  declined: "Declined by the candidate", expired: "Expired", hired: "Hire confirmed"
};
const rupees = value => `₹${Number(value).toLocaleString("en-IN")}`;
const when = value => value ? new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "";

function formFrom(offer) {
  const form = {};
  for (const field of [...FIELDS, ...PAY]) form[field] = offer[field] ?? (field === "pf_applicable" ? true : "");
  return form;
}

/** The candidate's job offer: HR drafts and sends; only administrators see or set the pay, and approve. */
export default function OfferPanel({ applicationId, stage, onStageChange }) {
  const auth = useAuth();
  const admin = auth?.user?.role === "admin";
  const toast = useToast();
  const [offer, setOffer] = useState(undefined);
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);

  const show = useCallback(found => {
    setOffer(found);
    setForm(found ? formFrom(found) : null);
  }, []);
  useEffect(() => {
    let live = true;
    apiRequest(`/offers/application/${applicationId}`)
      .then(result => { if (live) show(result.offer); })
      .catch(() => { if (live) show(null); });
    return () => { live = false; };
  }, [applicationId, show]);

  async function act(path, options, success) {
    setBusy(true);
    try {
      const result = await apiRequest(path, options);
      show(result);
      if (result.status === "sent") onStageChange?.("offer");
      toast.success(result.email_note || success);
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
    }
  }
  const post = (action, body, success) => act(`/offers/${offer.id}/${action}`, { method: "POST", body }, success);
  const reasoned = (action, question, success) => {
    const reason = window.prompt(question);
    if (reason && reason.trim().length >= 3) post(action, { reason: reason.trim() }, success);
  };

  function save(event) {
    event.preventDefault();
    const changes = {};
    for (const field of [...FIELDS, ...(admin ? PAY : [])]) {
      let value = form[field];
      if (["valid_days", "annual_ctc"].includes(field)) value = value === "" ? null : Number(value);
      else if (typeof value === "string") value = value.trim() || null;
      if (value !== (offer[field] ?? null)) changes[field] = value;
    }
    if (!Object.keys(changes).length) return;
    act(`/offers/${offer.id}`, { method: "PATCH", body: changes }, "Offer saved.");
  }

  if (offer === undefined) return null;
  const closed = ["hired", "rejected"].includes(stage);
  if (!offer) {
    if (closed) return null;
    return (
      <section className="panel offer-panel" aria-labelledby="offer-title">
        <div className="panel-heading"><div><div className="eyebrow">OFFER · YOU DECIDE</div><h2 id="offer-title">No offer yet</h2><p className="muted">An offer is filled from the job. An administrator sets the pay and approves it; then you send it, and the candidate accepts or declines through a one-time link.</p></div>
          <button type="button" className="button button-primary" disabled={busy} onClick={() => act("/offers", { method: "POST", body: { application_id: applicationId } }, "Offer draft prepared.")}>{busy ? "Preparing…" : "Prepare offer"}</button></div>
      </section>
    );
  }

  const editable = offer.status === "draft" || (admin && offer.status === "pending_approval");
  const field = (name, label, props = {}) => (
    <label>{label}<input name={name} value={form[name] ?? ""} disabled={!editable || busy} onChange={e => setForm({ ...form, [name]: e.target.value })} {...props} /></label>
  );
  const salary = offer.salary;
  const answer = offer.response;
  return (
    <section className="panel offer-panel" aria-labelledby="offer-title">
      <div className="panel-heading"><div><div className="eyebrow">OFFER {offer.code} · VERSION {offer.version}{offer.automatic ? " · PREPARED AUTOMATICALLY" : ""}</div><h2 id="offer-title">{offer.position_title}</h2>
        <p className="muted">{offer.status_text}{offer.status === "sent" && offer.expires_at ? ` · open until ${when(offer.expires_at)}` : ""}{offer.status === "sent" && offer.first_viewed_at ? " · the candidate opened it" : ""}</p></div>
        <span className={`badge offer-${offer.status}`}>{offer.status.replaceAll("_", " ")}</span></div>
      {answer && <p className={answer.decision === "accept" ? "offer-answer offer-answer-yes" : "offer-answer"}>{answer.decision === "accept" ? `Accepted by ${answer.signed_name} on ${when(offer.responded_at)}.` : `Declined on ${when(offer.responded_at)}${answer.reason ? `: “${answer.reason}”` : "."}`}</p>}
      <form className="form-grid offer-form" onSubmit={save}>
        {field("position_title", "Position", { required: true, maxLength: 180 })}
        {field("department", "Department", { maxLength: 120 })}
        {field("location", "Location", { maxLength: 180 })}
        {field("employment_type", "Employment type", { maxLength: 40 })}
        {field("joining_date", "Joining date", { type: "date", required: true })}
        {field("valid_days", "Days to answer", { type: "number", min: 1, max: 60 })}
        {admin && field("annual_ctc", "Annual CTC (₹)", { type: "number", min: 1, step: 1 })}
        {admin && <label className="offer-check"><input type="checkbox" checked={Boolean(form.pf_applicable)} disabled={!editable || busy} onChange={e => setForm({ ...form, pf_applicable: e.target.checked })} />Provident fund applies</label>}
        <label className="offer-wide">Other terms (printed on the letter)<textarea rows="3" maxLength="3000" value={form.notes ?? ""} disabled={!editable || busy} onChange={e => setForm({ ...form, notes: e.target.value })} /></label>
        {editable && <div className="offer-wide"><button className="button button-quiet" disabled={busy}>{busy ? "Saving…" : "Save changes"}</button></div>}
      </form>
      {admin && salary ? (
        <div className="offer-salary"><b>Salary breakdown (per month)</b>
          <dl><dt>Basic</dt><dd>{rupees(salary.basic)}</dd><dt>House rent allowance</dt><dd>{rupees(salary.hra)}</dd><dt>Special allowance</dt><dd>{rupees(salary.special_allowance)}</dd><dt>Gross</dt><dd>{rupees(salary.gross)}</dd>{salary.employer_pf > 0 && <><dt>Employer PF</dt><dd>{rupees(salary.employer_pf)}</dd></>}{salary.employer_esi > 0 && <><dt>Employer ESI</dt><dd>{rupees(salary.employer_esi)}</dd></>}<dt>Cost to company</dt><dd>{rupees(salary.monthly_ctc)}</dd></dl></div>
      ) : !admin && <p className="muted">Pay: {offer.pay_set ? "set by an administrator (only administrators see it)." : "not set yet. An administrator sets it when approving."}</p>}
      <div className="offer-actions">
        {offer.status === "draft" && <button type="button" className="button button-quiet" disabled={busy} onClick={() => post("submit", undefined, "Sent for approval. Administrators were notified.")}>Send for approval</button>}
        {admin && ["draft", "pending_approval"].includes(offer.status) && <button type="button" className="button button-primary" disabled={busy || !offer.annual_ctc} title={offer.annual_ctc ? "" : "Set the annual CTC first"} onClick={() => post("approve", undefined, "Offer approved.")}>Approve</button>}
        {admin && offer.status === "pending_approval" && <button type="button" className="button button-quiet" disabled={busy} onClick={() => reasoned("send-back", "What should be changed? (sent to whoever asked for approval)", "Offer sent back.")}>Send back</button>}
        {offer.status === "approved" && <button type="button" className="button button-primary" disabled={busy} onClick={() => window.confirm("Email the offer to the candidate with a one-time link to accept or decline?") && post("send", undefined, "Offer sent to the candidate.")}>{busy ? "Sending…" : "Send to candidate"}</button>}
        {offer.status === "sent" && <button type="button" className="button button-quiet" disabled={busy} onClick={() => window.confirm("Send the offer again with a new link? The earlier link stops working; the deadline stays the same.") && post("send", undefined, "Offer sent again with a new link.")}>Resend link</button>}
        {REVISABLE.includes(offer.status) && <button type="button" className="button button-quiet" disabled={busy} onClick={() => { const note = window.prompt("Revise the offer? It becomes a new version that needs approval again, and the candidate's link stops working. Optional note:"); if (note !== null) post("revise", { note: note.trim() || null }, "New version drafted."); }}>Revise</button>}
        {admin && offer.pay_set && <button type="button" className="button button-quiet" disabled={busy} onClick={() => downloadFile(`/offers/${offer.id}/letter`, `offer-${offer.code}-v${offer.version}.pdf`).catch(err => toast.error(err.message))}>Download letter</button>}
        {WITHDRAWABLE.includes(offer.status) && <button type="button" className="button button-quiet danger-text" disabled={busy} onClick={() => reasoned("withdraw", "Why is the offer being withdrawn? (kept in the record; a candidate who received it is told it was withdrawn)", "Offer withdrawn.")}>Withdraw</button>}
        {offer.status === "withdrawn" && !closed && <button type="button" className="button button-quiet" disabled={busy} onClick={() => act("/offers", { method: "POST", body: { application_id: applicationId } }, "New offer draft prepared.")}>Prepare a new offer</button>}
      </div>
      {offer.status === "accepted" && <HireConfirm offer={offer} onHired={result => { onStageChange?.("hired"); apiRequest(`/offers/${offer.id}`).then(show).catch(() => {}); return result; }} />}
      {offer.history?.length > 0 && <details className="offer-history"><summary>History ({offer.history.length})</summary><ol>{offer.history.map((entry, index) => (
        <li key={index}><b>{ACTIONS[entry.action] || entry.action}</b> · v{entry.version} · {when(entry.at)}{entry.by_name ? ` · ${entry.by_name}` : ""}{entry.note ? <p>{entry.note}</p> : null}</li>
      ))}</ol></details>}
    </section>
  );
}

/**
 * An accepted offer becomes an employee: everything comes from the candidate and the offer (the approved pay too,
 * never shown here); HR picks the department, manager and whether to email a sign-up link.
 */
function HireConfirm({ offer, onHired }) {
  const toast = useToast();
  const [departments, setDepartments] = useState([]);
  const [people, setPeople] = useState([]);
  const [form, setForm] = useState({ department_id: "", manager_id: "", invite: true });
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const hired = Boolean(offer.employee_id);

  useEffect(() => {
    if (hired) return;
    apiRequest("/employees/departments").then(list => {
      setDepartments(list);
      const match = list.find(d => d.name.toLowerCase() === (offer.department || "").trim().toLowerCase());
      if (match) setForm(current => ({ ...current, department_id: current.department_id || match.id }));
    }).catch(() => setDepartments([]));
    apiRequest("/employees?page_size=100").then(page => setPeople(page.items.filter(p => p.status !== "exited"))).catch(() => setPeople([]));
  }, [hired, offer.department]);

  async function confirm(event) {
    event.preventDefault();
    if (!window.confirm("Add this person to the employee directory, file the signed letter and start their onboarding?")) return;
    setBusy(true);
    try {
      const created = await apiRequest(`/offers/${offer.id}/hire`, { method: "POST", body: {
        department_id: form.department_id || null, manager_id: form.manager_id || null, invite: form.invite } });
      setResult(created);
      toast.success(`${created.employee_name} is now ${created.employee_code}.`);
      onHired(created);
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
    }
  }

  if (result || hired) {
    const employeeId = result?.employee_id || offer.employee_id;
    return (
      <div className="hire-confirmed">
        <p><b>Hired{result ? ` as ${result.employee_code}` : ""}.</b> {offer.hired_at ? `Confirmed ${when(offer.hired_at)}.` : ""}</p>
        {result?.warnings?.map(warning => <p key={warning} className="muted">{warning}</p>)}
        {result?.invite?.signup_url && <InviteLinkCard invite={result.invite} />}
        <div className="offer-actions"><Link className="text-link" to={`/employees/${employeeId}`}>Employee record →</Link><Link className="text-link" to={`/onboarding?employee=${employeeId}`}>Onboarding checklist →</Link></div>
      </div>
    );
  }
  return (
    <form className="hire-form" onSubmit={confirm} aria-label="Confirm the hire">
      <p><b>Next: confirm the hire.</b> The employee record is filled from the candidate and this offer (name, contact, position, joining date and the approved pay), the signed letter is filed in their documents, and their onboarding checklist starts.</p>
      <div className="form-grid">
        <label>Department<select value={form.department_id} onChange={e => setForm({ ...form, department_id: e.target.value })}>
          <option value="">No department</option>{departments.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}</select></label>
        <label>Reporting manager<select value={form.manager_id} onChange={e => setForm({ ...form, manager_id: e.target.value })}>
          <option value="">No manager yet</option>{people.map(p => <option key={p.id} value={p.id}>{p.full_name}{p.designation ? ` · ${p.designation}` : ""}</option>)}</select></label>
        <label className="offer-check"><input type="checkbox" checked={form.invite} onChange={e => setForm({ ...form, invite: e.target.checked })} />Email a link to set up their self-service account</label>
      </div>
      <button className="button button-primary" disabled={busy}>{busy ? "Confirming…" : "Confirm hire"}</button>
    </form>
  );
}
