import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import InviteLinkCard from "../components/InviteLinkCard";
import { formatDate } from "../services/employeeOptions";
import { ROLE_LABELS } from "../services/navigation";

const STATUS_TEXT = { pending: "Waiting", used: "Joined", revoked: "Revoked", expired: "Expired" };

const ROLE_HELP = {
  recruiter: "Hiring only: jobs, candidates, interviews. No leave or salary data.",
  hr_manager: "Hiring, plus leave escalations and overrides across the company. No salary or payroll."
};

// Admin only. HR accounts (recruiters and HR managers) can only be created from an invitation made here, and only
// administrators assign or revoke the HR manager role.
export default function TeamAccessPage() {
  const toast = useToast();
  const [invites, setInvites] = useState(null);
  const [people, setPeople] = useState(null);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("recruiter");
  const [created, setCreated] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    apiRequest("/auth/invites").then(setInvites).catch(err => setError(err.message));
    apiRequest("/auth/hr-users").then(setPeople).catch(err => setError(err.message));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function invite(event) {
    event.preventDefault();
    setBusy(true);
    try {
      const result = await apiRequest("/auth/invites", { method: "POST", body: { email, role } });
      setCreated(result);
      setEmail("");
      load();
      toast.success(result.emailed ? "Invitation emailed." : "Invitation created. Copy the link and send it to them.");
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function changeRole(person, next) {
    const granting = next === "hr_manager";
    const reason = window.prompt(`${granting ? "Make" : "Change"} ${person.email} ${granting ? "an HR manager" : "back to recruiter"}? They will be signed out and get the new access when they sign in again. Reason (optional):`);
    if (reason === null) return;
    try {
      await apiRequest(`/auth/users/${person.id}/role`, { method: "PATCH", body: { role: next, reason: reason || null } });
      toast.success(`${person.email} is now ${granting ? "an HR manager" : "a recruiter"}.`);
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  async function revoke(item) {
    try {
      await apiRequest(`/auth/invites/${item.id}/revoke`, { method: "POST" });
      if (created?.id === item.id) setCreated(null);
      load();
      toast.success(`Invitation for ${item.email} revoked.`);
    } catch (err) {
      toast.error(err.message);
    }
  }

  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">TEAM ACCESS</div>
          <h1>HR team access<span className="heading-period">.</span></h1>
          <p className="muted">HR accounts are invite-only. Invite a work email: the one-time link is emailed when email is set up, and shown here to copy. Links expire after 7 days. Employees are invited from their own page under People, or verify their work email when they sign up.</p>
        </div>
      </div>
      <ErrorMessage>{error}</ErrorMessage>
      <section className="panel">
        <h2>Invite to the HR team</h2>
        <form className="holiday-form" onSubmit={invite} aria-label="Invite to the HR team">
          <input type="email" required aria-label="Work email to invite" placeholder="name@company.com" value={email} onChange={e => setEmail(e.target.value)} />
          <select aria-label="Role" value={role} onChange={e => setRole(e.target.value)}>
            <option value="recruiter">Recruiter</option>
            <option value="hr_manager">HR manager</option>
          </select>
          <button className="button button-primary button-small" disabled={busy}>{busy ? "Inviting…" : "Create invitation"}</button>
        </form>
        <p className="muted">{ROLE_HELP[role]}</p>
        {created && <InviteLinkCard invite={created} />}
      </section>
      <section className="panel list-panel">
        <h2>HR accounts</h2>
        <p className="muted">Reporting managers approve their own team's leave. HR managers handle what reaches HR, escalations and overrides. Administrator accounts come from the server settings and can't be changed here.</p>
        {!people ? <div className="loading-row"><span className="spinner" />Loading…</div> : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Email</th><th>Role</th><th>Access</th><th /></tr></thead>
              <tbody>
                {people.map(person => (
                  <tr key={person.id}>
                    <td>{person.email}{person.disabled && <small className="muted"> · disabled</small>}</td>
                    <td><span className={`badge role-${person.role}`}>{person.role_label}</span></td>
                    <td><small className="muted">{person.role === "admin" ? "Everything, including salaries and settings." : ROLE_HELP[person.role]}</small></td>
                    <td>
                      {person.role === "recruiter" && !person.disabled && <button className="button button-small" onClick={() => changeRole(person, "hr_manager")}>Make HR manager</button>}
                      {person.role === "hr_manager" && !person.disabled && <button className="button button-small" onClick={() => changeRole(person, "recruiter")}>Revoke HR manager</button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <section className="panel list-panel">
        <h2>Invitations</h2>
        {!invites ? <div className="loading-row"><span className="spinner" />Loading…</div> : invites.length === 0 ? (
          <EmptyState title="No invitations yet">Invite your first HR team member above.</EmptyState>
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Email</th><th>Role</th><th>Status</th><th>Created</th><th>Expires</th><th /></tr></thead>
              <tbody>
                {invites.map(item => (
                  <tr key={item.id}>
                    <td>{item.email}</td>
                    <td>{ROLE_LABELS[item.role] || item.role}</td>
                    <td><span className="badge">{STATUS_TEXT[item.status]}</span></td>
                    <td>{formatDate(item.created_at)}</td>
                    <td>{item.status === "pending" ? formatDate(item.expires_at) : "—"}</td>
                    <td>{item.status === "pending" && <button className="button button-small" onClick={() => revoke(item)}>Revoke</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
