import { useToast } from "./Toast";

// The one-time signup link from a new invitation (HR or employee). It is emailed when email is set up, and always
// shown here once so it can be copied and sent another way.
export default function InviteLinkCard({ invite }) {
  const toast = useToast();

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(invite.signup_url);
      toast.success("Invitation link copied.");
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
      <code aria-label="Invitation link">{invite.signup_url}</code>
      <button type="button" className="button button-small" onClick={copyLink}>Copy link</button>
    </div>
  );
}
