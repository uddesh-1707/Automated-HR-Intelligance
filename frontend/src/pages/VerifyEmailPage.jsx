import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { ErrorMessage } from "../components/Feedback";

// The link from the signup confirmation email. The account is created only when the person presses the button:
// opening the page alone does nothing, so email link scanners can't use up the one-time link.
export default function VerifyEmailPage() {
  const { authenticate } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const token = params.get("token") || "";
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function confirm() {
    setError("");
    setBusy(true);
    try {
      await authenticate("/auth/signup/verify-email/confirm", { token });
      navigate("/");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-visual"><div className="brand brand-light"><span className="brand-mark">H</span><span>HRMS Automated Intelligence<small>PEOPLE WORKSPACE</small></span></div><div className="auth-quote"><h1>Confirm your work email.</h1><p>This finishes the employee account you started on the signup page, with the password you chose there.</p></div></div>
      <main className="auth-panel"><div className="auth-form-wrap"><div className="eyebrow">EMPLOYEE SIGNUP</div><h2>Finish creating your account</h2>
        {token ? <p className="muted">Press the button to confirm this email address and sign in.</p>
          : <p className="muted">This link is missing its code. Open the link from the email again, or sign up again to get a new one.</p>}
        <ErrorMessage>{error}</ErrorMessage>
        {token && <button type="button" className="button button-primary button-wide" disabled={busy} onClick={confirm}>{busy ? "Confirming…" : "Confirm and create account"}<span>→</span></button>}
        <div className="auth-switch">Link expired? <Link to="/signup">Sign up again</Link> · <Link to="/login">Sign in</Link></div></div></main>
    </div>
  );
}
