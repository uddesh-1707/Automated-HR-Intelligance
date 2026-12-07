import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import InviteLinkCard from "../components/InviteLinkCard";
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
      toast.success(result.emailed ? "Invitation emailed." : "Invitation created. Copy the link and send it to them.");
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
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
          <p className="muted">HR accounts are invite-only. Invite a work email: the one-time link is emailed when email is set up, and shown here to copy. Links expire after 7 days. Employees are invited from their own page under People, or verify their work email when they sign up.</p>
        </div>
      </div>
      <ErrorMessage>{error}</ErrorMessage>
      <section className="panel">
        <h2>Invite a recruiter</h2>
        <form className="holiday-form" onSubmit={invite} aria-label="Invite a recruiter">
          <input type="email" required aria-label="Work email to invite" placeholder="name@company.com" value={email} onChange={e => setEmail(e.target.value)} />
          <button className="button button-primary button-small" disabled={busy}>{busy ? "Inviting…" : "Create invitation"}</button>
        </form>
        {created && <InviteLinkCard invite={created} />}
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
