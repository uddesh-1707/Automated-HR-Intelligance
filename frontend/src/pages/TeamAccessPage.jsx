import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import { formatDate } from "../services/employeeOptions";

const STATUS_TEXT = { pending: "Waiting", used: "Joined", revoked: "Revoked", expired: "Expired" };

// Admin only. HR (recruiter) accounts can only be created from an invitation made here.
export default function TeamAccessPage() {
  const toast = useToast();
  const [invites, setInvites] = useState(null);
  const [email, setEmail] = useState("");
  const [created, setCreated] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    apiRequest("/auth/invites").then(setInvites).catch(err => setError(err.message));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function invite(event) {
    event.preventDefault();
    setBusy(true);
    try {
      const result = await apiRequest("/auth/invites", { method: "POST", body: { email } });
      setCreated(result);
      setEmail("");
      load();
      toast.success("Invitation created. Copy the link and send it to them.");
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(created.signup_url);
      toast.success("Invitation link copied.");
    } catch {
      toast.error("Couldn't copy automatically. Select the link and copy it.");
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
          <h1>HR team invitations<span className="heading-period">.</span></h1>
          <p className="muted">HR accounts are invite-only. Invite a work email, then send the person the one-time link. Links expire after 7 days. Employees don't need an invitation: they sign up with the email in the employee directory.</p>
        </div>
      </div>
      <ErrorMessage>{error}</ErrorMessage>
      <section className="panel">
        <h2>Invite a recruiter</h2>
        <form className="holiday-form" onSubmit={invite} aria-label="Invite a recruiter">
          <input type="email" required aria-label="Work email to invite" placeholder="name@company.com" value={email} onChange={e => setEmail(e.target.value)} />
          <button className="button button-primary button-small" disabled={busy}>{busy ? "Inviting…" : "Create invitation"}</button>
        </form>
        {created && (
          <div className="side-card invite-link">
            <p>Send this link to <b>{created.email}</b>. It is shown only once.</p>
            <code aria-label="Invitation link">{created.signup_url}</code>
            <button type="button" className="button button-small" onClick={copyLink}>Copy link</button>
          </div>
        )}
      </section>
      <section className="panel list-panel">
        <h2>Invitations</h2>
        {!invites ? <div className="loading-row"><span className="spinner" />Loading…</div> : invites.length === 0 ? (
          <EmptyState title="No invitations yet">Invite your first recruiter above.</EmptyState>
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Email</th><th>Status</th><th>Created</th><th>Expires</th><th /></tr></thead>
              <tbody>
                {invites.map(item => (
                  <tr key={item.id}>
                    <td>{item.email}</td>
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
