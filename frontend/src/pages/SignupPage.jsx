import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { apiRequest } from "../services/api";
import { ErrorMessage } from "../components/Feedback";

const ACCOUNT_TYPES = {
  employee: {
    label: "I'm an employee",
    intro: "Use the work email HR has in the employee directory. We'll email you a link to confirm it's yours before the account is created.",
    invitedIntro: "HR invited you. Choose a password to create your account.",
    note: "If HR sent you an invitation link, open it to skip the email check."
  },
  hr: {
    label: "I'm on the HR team",
    intro: "HR accounts are invite-only. Open the invitation link an administrator sent you, or paste its code below.",
    note: "Your access (recruiter or HR manager) comes from the invitation. Administrator access is restricted."
  }
};

function initialType(params) {
  if (params.get("type") === "employee") return "employee";
  if (params.get("type") === "hr" || params.get("invite")) return "hr";
  return "employee";
}

export default function SignupPage() {
  const { authenticate } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const linkToken = params.get("invite") || "";
  const [accountType, setAccountType] = useState(() => initialType(params));
  const [form, setForm] = useState({ email: params.get("email") || "", password: "" });
  const [inviteToken, setInviteToken] = useState(linkToken);
  const [sentTo, setSentTo] = useState("");
  const [sentMessage, setSentMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const copy = ACCOUNT_TYPES[accountType];
  // An employee invitation link carries its own token; without one, employees verify their email instead.
  const employeeInvite = accountType === "employee" && params.get("type") === "employee" && linkToken;

  async function submit(event) {
    event.preventDefault();
    setError("");
    if (form.password.length < 12) {
      setError("Use a password with at least 12 characters.");
      return;
    }
    setBusy(true);
    try {
      if (accountType === "employee" && !employeeInvite) {
        const result = await apiRequest("/auth/signup/verify-email", { method: "POST", body: form });
        setSentTo(form.email);
        setSentMessage(result.message);
        return;
      }
      const body = { ...form, account_type: accountType };
      if (accountType === "hr") body.invite_token = inviteToken.trim();
      else body.invite_token = linkToken;
      await authenticate("/auth/signup", body);
      navigate("/");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  const visual = (
    <div className="auth-visual"><div className="brand brand-light"><span className="brand-mark">H</span><span>HRMS Automated Intelligence<small>PEOPLE WORKSPACE</small></span></div><div className="auth-quote"><h1>Employees confirm their work email. HR joins by invitation.</h1><p>An employee account is created only after the person proves the work email is theirs: through HR's invitation link, or a link we email to that address. An HR account needs an administrator's invitation.</p>
      <ul className="auth-role-list">
        <li><b>Employees</b><span>Your own profile, attendance, leave and payslips. Your salary is visible only to you and administrators.</span></li>
        <li><b>HR team</b><span>Hiring and people records</span></li>
      </ul></div></div>
  );

  if (sentTo) {
    return (
      <div className="auth-page">
        {visual}
        <main className="auth-panel"><div className="auth-form-wrap"><div className="eyebrow">CHECK YOUR EMAIL</div><h2>Confirm your email</h2>
          <p className="muted">{sentMessage}</p>
          <p className="muted">We sent it to <b>{sentTo}</b>. The link works once. If nothing arrives within a few minutes, check spam or ask HR for an invitation link.</p>
          <button type="button" className="button button-wide" onClick={() => { setSentTo(""); setForm({ ...form, password: "" }); }}>Use a different email</button>
          <div className="auth-switch">Already confirmed? <Link to="/login">Sign in</Link></div></div></main>
      </div>
    );
  }

  return (
    <div className="auth-page">
      {visual}
      <main className="auth-panel"><div className="auth-form-wrap"><div className="eyebrow">CREATE ACCOUNT</div><h2>Create your account</h2>
        <div className="account-switch" role="radiogroup" aria-label="Account type">
          {Object.entries(ACCOUNT_TYPES).map(([value, item]) => (
            <button key={value} type="button" role="radio" aria-checked={accountType === value} className={accountType === value ? "selected" : ""} onClick={() => { setAccountType(value); setError(""); }}>{item.label}</button>
          ))}
        </div>
        <p className="muted">{employeeInvite ? copy.invitedIntro : copy.intro}</p><ErrorMessage>{error}</ErrorMessage>
        <form onSubmit={submit} className="stack-form">
          <label>Work email<input type="email" required autoComplete="email" value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} placeholder="you@company.com" /></label>
          <label>Password<input type="password" required minLength="12" maxLength="128" autoComplete="new-password" value={form.password} onChange={e => setForm({ ...form, password: e.target.value })} placeholder="At least 12 characters" /></label>
          {accountType === "hr" && <label>Invitation code<input required value={inviteToken} onChange={e => setInviteToken(e.target.value)} placeholder="From your invitation link" /></label>}
          <button className="button button-primary button-wide" disabled={busy}>
            {busy ? "Working…" : accountType === "hr" ? "Create HR account" : employeeInvite ? "Create employee account" : "Email me a confirmation link"}<span>→</span>
          </button>
        </form>
        <div className="auth-switch">Already have an account? <Link to="/login">Sign in</Link></div><div className="auth-secure">◈ <span>{copy.note}</span></div></div></main>
    </div>
  );
}
