import { useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import { EMPLOYEE_STATUSES, EMPLOYMENT_TYPES, formatDate, formatMoney, label } from "../services/employeeOptions";

export default function MyProfilePage() {
  const toast = useToast();
  const [profile, setProfile] = useState(null);
  const [phone, setPhone] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    apiRequest("/me/profile")
      .then(result => { setProfile(result); setPhone(result.phone || ""); })
      .catch(err => setError(err.message));
  }, []);

  async function savePhone(event) {
    event.preventDefault();
    setSaving(true);
    try {
      const updated = await apiRequest("/me/profile", { method: "PATCH", body: { phone: phone.trim() || null } });
      setProfile(updated);
      toast.success("Your phone number has been updated.");
    } catch (err) {
      toast.error(err.message);
    } finally {
      setSaving(false);
    }
  }

  if (error) return <ErrorMessage>{error}</ErrorMessage>;
  if (!profile) return <div className="loading-row"><span className="spinner" />Loading your profile…</div>;

  const details = [
    ["Employee code", <span className="mono">{profile.employee_code}</span>],
    ["Work email", profile.email],
    ["Department", profile.department_name || "—"],
    ["Designation", profile.designation || "—"],
    ["Manager", profile.manager_name || "—"],
    ["Employment type", label(EMPLOYMENT_TYPES, profile.employment_type)],
    ["Work location", profile.work_location || "—"],
    ["Date of joining", formatDate(profile.date_of_joining)],
    ["People reporting to you", profile.direct_report_count]
  ];

  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">MY PROFILE</div>
          <h1>Hello, {profile.full_name.split(" ")[0]}<span className="heading-period">.</span></h1>
          <p className="muted">This is the record HR keeps for you. If something is wrong, contact HR to fix it.</p>
        </div>
        <span className={`badge employee-${profile.status}`}>{label(EMPLOYEE_STATUSES, profile.status)}</span>
      </div>

      <div className="detail-grid">
        <section className="panel side-card">
          <div className="eyebrow">EMPLOYMENT DETAILS</div>
          <h2>{profile.full_name}</h2>
          <div className="side-divider" />
          {details.map(([name, value]) => <div className="metadata" key={name}><span>{name}</span><b>{value}</b></div>)}
        </section>

        <aside className="detail-side">
          <section className="panel side-card">
            <div className="eyebrow">CONTACT</div>
            <form className="stack-form" onSubmit={savePhone}>
              <label>Phone number<input maxLength="40" value={phone} onChange={e => setPhone(e.target.value)} placeholder="+91 98765 43210" /></label>
              <button className="button button-primary" disabled={saving || phone.trim() === (profile.phone || "")}>{saving ? "Saving…" : "Save phone number"}</button>
            </form>
          </section>
          <section className="panel side-card">
            <div className="eyebrow">COMPENSATION</div>
            <div className="metadata"><span>Annual salary (CTC)</span><b>{formatMoney(profile.compensation)}</b></div>
            <small className="muted">Only you and administrators can see this.</small>
          </section>
        </aside>
      </div>
    </div>
  );
}
