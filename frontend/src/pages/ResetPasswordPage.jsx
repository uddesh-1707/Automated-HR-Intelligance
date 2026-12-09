import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ErrorMessage } from "../components/Feedback";
import { useAuth } from "../context/AuthContext";
import { apiRequest } from "../services/api";

// The one-time link an administrator creates on the employee's page. Opening it changes nothing (email scanners
// may open links): the password changes only when the form is sent, and then every existing session is signed out.
export default function ResetPasswordPage() {
  const auth = useAuth();
  const [params] = useSearchParams();
  const token = params.get("token") || "";
  const [account, setAccount] = useState(null);
  const [linkError, setLinkError] = useState(token ? "" : "This link is missing its code. Open the link you were sent again.");
  const [form, setForm] = useState({ password: "", confirm: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  useEffect(() => {
    if (!token) return undefined;
    let current = true;
    // The token goes in the body, not the URL, so it stays out of server access logs.
    apiRequest("/auth/password-reset/check", { method: "POST", body: { token } })
      .then(result => { if (current) setAccount(result); })
      .catch(err => { if (current) setLinkError(err.message); });
    return () => { current = false; };
  }, [token]);

  async function submit(event) {
    event.preventDefault();
    setError("");
    if (form.password !== form.confirm) {
      setError("The two passwords don't match.");
      return;
    }
    setBusy(true);
    try {
      await apiRequest("/auth/password-reset", { method: "POST", body: { token, password: form.password } });
      // Every session of the reset account was signed out: if this browser is signed in as that account, drop it so
      // "Sign in" shows the form. Anyone else signed in here (an admin testing the link) stays signed in.
      const resetEmail = (account?.email || "").trim().toLowerCase();
      if (auth?.user && resetEmail && (auth.user.email || "").trim().toLowerCase() === resetEmail) auth.logout();
      setDone(true);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-visual"><div className="brand brand-light"><span className="brand-mark">H</span><span>HRMS Automated Intelligence<small>PEOPLE WORKSPACE</small></span></div><div className="auth-quote"><h1>Choose a new password.</h1><p>Your administrator sent you this link. It works once; after you use it, you're signed out on every device.</p></div></div>
      <main className="auth-panel"><div className="auth-form-wrap"><div className="eyebrow">PASSWORD RESET</div><h2>Set a new password</h2>
        {done ? (
          <>
            <p className="muted">Your password has been changed. Sign in with the new password.</p>
            <Link className="button button-primary button-wide" to="/login">Go to sign in<span>→</span></Link>
          </>
        ) : linkError ? (
          <ErrorMessage>{linkError}</ErrorMessage>
        ) : !account ? (
          <div className="loading-row" role="status"><span className="spinner" />Checking the link…</div>
        ) : (
          <>
            <p className="muted">For <b>{account.email}</b>.</p>
            <ErrorMessage>{error}</ErrorMessage>
            <form onSubmit={submit} className="stack-form">
              <label>New password<input type="password" required minLength="12" maxLength="128" autoComplete="new-password" value={form.password}
                onChange={e => setForm({ ...form, password: e.target.value })} placeholder="At least 12 characters" /></label>
              <label>Repeat the new password<input type="password" required minLength="12" maxLength="128" autoComplete="new-password" value={form.confirm}
                onChange={e => setForm({ ...form, confirm: e.target.value })} /></label>
              <button className="button button-primary button-wide" disabled={busy}>{busy ? "Saving…" : "Change password"}<span>→</span></button>
            </form>
          </>
        )}
        <div className="auth-switch"><Link to="/login">Back to sign in</Link></div></div></main>
    </div>
  );
}
