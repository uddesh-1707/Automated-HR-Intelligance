import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { ErrorMessage } from "../components/Feedback";

export default function LoginPage() {
  const { authenticate } = useAuth();
  const navigate = useNavigate();
  const [form, setForm] = useState({ email: "", password: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      await authenticate("/auth/login", form);
      navigate("/");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="auth-page">
      <div className="auth-visual">
        <div className="brand brand-light"><span className="brand-mark">H</span><span>HRMS Automated Intelligence<small>HR WORKSPACE</small></span></div>
        <div className="auth-quote"><h1>Hiring, people records, attendance, leave and payroll.</h1>
          <ul className="auth-role-list">
            <li><b>HR team</b><span>Recruitment, interviews, employee records, attendance, leave and documents</span></li>
            <li><b>Employees</b><span>Your own profile, attendance, leave and finalized payslips</span></li>
            <li><b>Administrators</b><span>Everything above, plus salaries, payroll and HR invitations</span></li>
          </ul></div>
      </div>
      <main className="auth-panel"><div className="auth-form-wrap"><div className="eyebrow">WELCOME BACK</div><h2>Sign in</h2><p className="muted">Employees and HR staff both sign in here. You'll land in the right workspace.</p><ErrorMessage>{error}</ErrorMessage>
        <form onSubmit={submit} className="stack-form"><label>Work email<input autoComplete="username" type="email" required value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} placeholder="you@company.com" /></label><label>Password<input autoComplete="current-password" type="password" required value={form.password} onChange={e => setForm({ ...form, password: e.target.value })} placeholder="Enter your password" /></label><button className="button button-primary button-wide" disabled={busy}>{busy ? "Signing in…" : "Sign in"}<span>→</span></button></form>
        <div className="auth-switch">New here? <Link to="/signup">Create your account</Link> (employee or HR)</div><div className="auth-secure">◈ <span>Employees see only their own record · HR data stays with HR</span></div></div></main>
    </div>
  );
}

