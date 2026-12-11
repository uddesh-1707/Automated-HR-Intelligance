import { useToast } from "./Toast";

// A one-time link: a signup invitation (HR or employee), a password reset or a candidate's status page. It is emailed when email is set up, and
// always shown here once so it can be copied and sent another way.
export default function InviteLinkCard({ invite, kind = "invite" }) {
  const toast = useToast();
  const url = { reset: invite.reset_url, status: invite.status_url }[kind] ?? invite.signup_url;
  const name = { reset: "Reset link", status: "Status link" }[kind] ?? "Invitation link";

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(url);
      toast.success(`${name} copied.`);
    } catch {
      toast.error("Couldn't copy automatically. Select the link and copy it.");
    }
  }

  return (
    <div className="side-card invite-link">
      <p>
        {invite.emailed
          ? <>We emailed this link to <b>{invite.email}</b>. You can also copy it below. It is shown only once.</>
          : <>Send this link to <b>{invite.email}</b>. It is shown only once.</>}
      </p>
      {!invite.emailed && invite.email_error && <p className="muted">{invite.email_error}</p>}
      <code aria-label={name}>{url}</code>
      <button type="button" className="button button-small" onClick={copyLink}>Copy link</button>
    </div>
  );
}
