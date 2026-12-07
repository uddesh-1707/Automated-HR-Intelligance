import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { ErrorMessage } from "../components/Feedback";

const ACCOUNT_TYPES = {
  employee: {
    label: "I'm an employee",
    intro: "Use the work email HR added to the employee directory. You'll be able to see your own record and keep your contact details up to date.",
    note: "Your email must already be in the employee directory. If it isn't, ask HR to add you first."
  },
  hr: {
    label: "I'm on the HR team",
    intro: "HR accounts are invite-only. Open the invitation link an administrator sent you, or paste its code below.",
    note: "New HR accounts have recruiter access. Administrator access is restricted."
  }
};

export default function SignupPage() {
  const { authenticate } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const invitedToken = params.get("invite") || "";
  const [accountType, setAccountType] = useState(invitedToken ? "hr" : "employee");
  const [form, setForm] = useState({ email: params.get("email") || "", password: "" });
  const [inviteToken, setInviteToken] = useState(invitedToken);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const copy = ACCOUNT_TYPES[accountType];

  async function submit(event) {
    event.preventDefault();
    setError("");
    if (form.password.length < 12) {
      setError("Use a password with at least 12 characters.");
      return;
    }
    setBusy(true);
    try {
      const body = { ...form, account_type: accountType };
      if (accountType === "hr") body.invite_token = inviteToken.trim();
      await authenticate("/auth/signup", body);
      navigate("/");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-visual"><div className="brand brand-light"><span className="brand-mark">H</span><span>HRMS Automated Intelligence<small>PEOPLE WORKSPACE</small></span></div><div className="auth-quote"><h1>Employees sign up with their work email. HR joins by invitation.</h1><p>An employee account needs the email HR already has in the employee directory. An HR account needs the invitation code from an administrator's link.</p>
          <ul className="auth-role-list">
            <li><b>Employees</b><span>Your own profile, attendance, leave and payslips. Your salary is visible only to you and administrators.</span></li>
            <li><b>HR team</b><span>Hiring and people records</span></li>
          </ul></div></div>
      <main className="auth-panel"><div className="auth-form-wrap"><div className="eyebrow">CREATE ACCOUNT</div><h2>Create your account</h2>
        <div className="account-switch" role="radiogroup" aria-label="Account type">
          {Object.entries(ACCOUNT_TYPES).map(([value, item]) => (
            <button key={value} type="button" role="radio" aria-checked={accountType === value} className={accountType === value ? "selected" : ""} onClick={() => { setAccountType(value); setError(""); }}>{item.label}</button>
          ))}
        </div>
        <p className="muted">{copy.intro}</p><ErrorMessage>{error}</ErrorMessage>
        <form onSubmit={submit} className="stack-form"><label>Work email<input type="email" required autoComplete="email" value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} placeholder="you@company.com" /></label><label>Password<input type="password" required minLength="12" maxLength="128" autoComplete="new-password" value={form.password} onChange={e => setForm({ ...form, password: e.target.value })} placeholder="At least 12 characters" /></label>{accountType === "hr" && <label>Invitation code<input required value={inviteToken} onChange={e => setInviteToken(e.target.value)} placeholder="From your invitation link" /></label>}<button className="button button-primary button-wide" disabled={busy}>{busy ? "Creating account…" : accountType === "employee" ? "Create employee account" : "Create HR account"}<span>→</span></button></form>
        <div className="auth-switch">Already have an account? <Link to="/login">Sign in</Link></div><div className="auth-secure">◈ <span>{copy.note}</span></div></div></main>
    </div>
  );
}
