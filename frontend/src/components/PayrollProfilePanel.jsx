import { useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { useToast } from "./Toast";
import { ErrorMessage } from "./Feedback";
import { TAX_REGIMES, rupees } from "../services/payrollOptions";

const TEXT_FIELDS = ["pan", "uan", "bank_account", "ifsc", "opening_fy"];

function toForm(profile) {
  const form = { ...profile };
  for (const key of [...TEXT_FIELDS, "pt_state"]) form[key] = profile[key] ?? "";
  return form;
}

/** Admin-only payroll details for one employee: tax regime, state, statutory IDs, bank, opening balances. */
export default function PayrollProfilePanel({ employeeId, salaryVersion }) {
  const toast = useToast();
  const [form, setForm] = useState(null);
  const [states, setStates] = useState({});
  const [structure, setStructure] = useState(null);
  const [structureError, setStructureError] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    apiRequest(`/payroll/employees/${employeeId}/profile`).then(profile => setForm(toForm(profile))).catch(err => setError(err.message));
    apiRequest("/payroll/settings").then(settings => setStates(settings.professional_tax)).catch(err => setError(err.message));
  }, [employeeId]);

  useEffect(() => {
    setStructureError("");
    apiRequest(`/payroll/employees/${employeeId}/structure`).then(setStructure).catch(err => { setStructure(null); setStructureError(err.message); });
  }, [employeeId, salaryVersion]);

  function change(event) {
    const { name, value, type, checked } = event.target;
    setForm(current => ({ ...current, [name]: type === "checkbox" ? checked : value }));
  }

  async function save(event) {
    event.preventDefault();
    setSaving(true);
    try {
      const body = { ...form, old_regime_deductions: Number(form.old_regime_deductions) || 0, opening_gross: Number(form.opening_gross) || 0, opening_tds: Number(form.opening_tds) || 0 };
      for (const key of [...TEXT_FIELDS, "pt_state"]) body[key] = body[key].trim() === "" ? null : body[key].trim();
      const saved = await apiRequest(`/payroll/employees/${employeeId}/profile`, { method: "PUT", body });
      setForm(toForm(saved));
      apiRequest(`/payroll/employees/${employeeId}/structure`).then(setStructure).catch(() => {});
      toast.success("Payroll details saved.");
    } catch (err) {
      toast.error(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="panel" aria-label="Payroll details">
      <div className="panel-heading"><div><div className="eyebrow">ADMIN ONLY</div><h2>Payroll details</h2><p className="muted">PAN and bank details print on payslips (bank account masked).</p></div></div>
      <ErrorMessage>{error}</ErrorMessage>
      {structure ? (
        <div className="payroll-structure">
          {[["Monthly CTC", structure.monthly_ctc], ["Basic", structure.basic], ["HRA", structure.hra], ["Special allowance", structure.special_allowance], ["Monthly gross", structure.gross], ["Employer PF", structure.employer_pf], ["Employer ESI", structure.employer_esi]]
            .map(([name, value]) => <div key={name}><span>{name}</span><b>{rupees(value)}</b></div>)}
        </div>
      ) : structureError ? <p className="muted">{structureError}</p> : null}
      {form && (
        <form className="form-grid" onSubmit={save}>
          <label>Tax regime
            <select name="tax_regime" value={form.tax_regime} onChange={change}>{TAX_REGIMES.map(([key, text]) => <option key={key} value={key}>{text}</option>)}</select>
          </label>
          <label>Professional tax state
            <select name="pt_state" value={form.pt_state} onChange={change}>
              <option value="">Not set</option>
              {Object.entries(states).map(([code, rule]) => <option key={code} value={code}>{code} · {rule.name}</option>)}
            </select>
          </label>
          <label>PAN<input name="pan" value={form.pan} onChange={change} placeholder="ABCDE1234F" maxLength="10" /></label>
          <label>UAN (PF)<input name="uan" value={form.uan} onChange={change} placeholder="12 digits" maxLength="14" /></label>
          <label>Bank account number<input name="bank_account" value={form.bank_account} onChange={change} inputMode="numeric" maxLength="20" /></label>
          <label>IFSC<input name="ifsc" value={form.ifsc} onChange={change} placeholder="HDFC0001234" maxLength="11" /></label>
          <label className="inline-check"><input type="checkbox" name="pf_applicable" checked={form.pf_applicable} onChange={change} /> Provident fund applies</label>
          <label>Old-regime deductions for the year (80C, 80D…) <small>Used only under the old regime</small>
            <input type="number" min="0" step="1" name="old_regime_deductions" value={form.old_regime_deductions} onChange={change} disabled={form.tax_regime !== "old"} />
          </label>
          <label>Opening balance: financial year <small>Salary paid outside this system, e.g. 2026-27</small>
            <input name="opening_fy" value={form.opening_fy} onChange={change} placeholder="2026-27" pattern="\d{4}-\d{2}" />
          </label>
          <label>Opening gross salary (₹)<input type="number" min="0" step="1" name="opening_gross" value={form.opening_gross} onChange={change} /></label>
          <label>Opening TDS deducted (₹)<input type="number" min="0" step="1" name="opening_tds" value={form.opening_tds} onChange={change} /></label>
          <div className="form-actions full"><button className="button button-primary" disabled={saving}>{saving ? "Saving…" : "Save payroll details"}</button></div>
        </form>
      )}
    </section>
  );
}
