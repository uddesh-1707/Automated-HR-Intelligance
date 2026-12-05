import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { apiRequest } from "../services/api";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import { todayIst } from "../services/attendanceOptions";
import { downloadFile, formatDays, monthLabel, payslipFilename, previousMonth, rupees } from "../services/payrollOptions";

const VIEWS = [["runs", "Payroll runs"], ["settings", "Settings"]];

/** Admin-only (the route and nav link are hidden from recruiters; the API returns 403 for them anyway). */
export default function PayrollPage() {
  const [params, setParams] = useSearchParams();
  const runId = params.get("run");
  const view = VIEWS.some(([key]) => key === params.get("view")) ? params.get("view") : "runs";
  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">PAYROLL · INDIA</div>
          <h1>Payroll<span className="heading-period">.</span></h1>
          <p className="muted">Monthly salary from each employee's CTC and attendance: PF, ESI, professional tax and TDS are deducted, and payslips go to employees when you finalize a run.</p>
        </div>
      </div>
      <div className="view-tabs" role="tablist" aria-label="Payroll views">
        {VIEWS.map(([key, text]) => (
          <button key={key} role="tab" aria-selected={!runId && view === key} className={!runId && view === key ? "selected" : ""} onClick={() => setParams({ view: key })}>{text}</button>
        ))}
      </div>
      {runId ? <RunDetail runId={runId} onClose={() => setParams({ view: "runs" })} onOpen={id => setParams({ run: id })} />
        : view === "settings" ? <Settings /> : <Runs onOpen={id => setParams({ run: id })} />}
    </div>
  );
}

function Runs({ onOpen }) {
  const toast = useToast();
  const [data, setData] = useState(null);
  const [page, setPage] = useState(1);
  const [month, setMonth] = useState(previousMonth(todayIst()));
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    apiRequest(`/payroll/runs?page=${page}&page_size=24`).then(setData).catch(err => setError(err.message));
  }, [page]);

  async function create(event) {
    event.preventDefault();
    setCreating(true);
    try {
      const run = await apiRequest("/payroll/runs", { method: "POST", body: { month } });
      toast.success(`Draft payroll for ${monthLabel(month)} calculated.`);
      onOpen(run.id);
    } catch (err) {
      toast.error(err.message);
    } finally {
      setCreating(false);
    }
  }

  const runs = data?.items;
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  return (
    <section className="panel list-panel">
      <ErrorMessage>{error}</ErrorMessage>
      <div className="list-toolbar">
        <div><h2>Payroll runs <span className="count-pill">{data?.total ?? 0}</span></h2><p className="muted">A run is a draft until you finalize it. Drafts can be recalculated after attendance or salary changes.</p></div>
        <form className="filters" onSubmit={create} aria-label="Start a payroll run">
          <input type="month" required aria-label="Payroll month" value={month} max={todayIst().slice(0, 7)} onChange={e => setMonth(e.target.value)} />
          <button className="button button-primary" disabled={creating}>{creating ? "Calculating…" : "Run payroll"}</button>
        </form>
      </div>
      {!runs ? <div className="loading-row"><span className="spinner" />Loading runs…</div> : runs.length === 0 ? (
        <EmptyState title="No payroll runs yet">Pick a month and run payroll to see a draft. Nothing is paid or shown to employees until you finalize it.</EmptyState>
      ) : (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Month</th><th>Status</th><th>People</th><th className="num">Gross</th><th className="num">Deductions</th><th className="num">Net pay</th><th className="num">Employer cost</th><th>Warnings</th></tr></thead>
            <tbody>
              {runs.map(run => (
                <tr key={run.id}>
                  <td><button className="text-link" onClick={() => onOpen(run.id)}>{monthLabel(run.month)}</button></td>
                  <td><RunStatus status={run.status} /></td>
                  <td>{run.employee_count}</td>
                  <td className="num">{rupees(run.totals.gross)}</td>
                  <td className="num">{rupees(run.totals.deductions)}</td>
                  <td className="num"><b>{rupees(run.totals.net_pay)}</b></td>
                  <td className="num">{rupees(run.totals.employer_cost)}</td>
                  <td>{run.warnings.length ? <span className="badge payroll-warn">{run.warnings.length}</span> : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {pages > 1 && (
        <div className="pagination">
          <button className="button button-quiet button-small" disabled={page <= 1} onClick={() => setPage(page - 1)}>← Newer</button>
          <span>Page {page} of {pages}</span>
          <button className="button button-quiet button-small" disabled={page >= pages} onClick={() => setPage(page + 1)}>Older →</button>
        </div>
      )}
    </section>
  );
}

function RunStatus({ status }) {
  return <span className={`badge payroll-${status}`}>{status === "finalized" ? "Finalized" : "Draft"}</span>;
}

function RunDetail({ runId, onClose }) {
  const toast = useToast();
  const [run, setRun] = useState(null);
  const [acknowledged, setAcknowledged] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => apiRequest(`/payroll/runs/${runId}`).then(setRun).catch(err => setError(err.message)), [runId]);
  useEffect(() => {
    setRun(null);
    load();
  }, [load]);

  async function act(action, label) {
    setBusy(true);
    try {
      if (action === "delete") {
        if (!window.confirm(`Delete the draft payroll for ${monthLabel(run.month)}?`)) return;
        await apiRequest(`/payroll/runs/${run.id}`, { method: "DELETE" });
        toast.success("Draft deleted.");
        onClose();
        return;
      }
      if (action === "finalize" && !window.confirm(`Finalize ${monthLabel(run.month)}? Payslips become visible to employees and the run can no longer change.`)) return;
      const body = action === "finalize" ? { acknowledge_warnings: acknowledged } : undefined;
      const updated = await apiRequest(`/payroll/runs/${run.id}/${action}`, { method: "POST", body });
      setRun(updated);
      setAcknowledged(false);
      toast.success(label);
    } catch (err) {
      toast.error(err.message);
      if (err.status === 409) {  // e.g. figures changed and were recalculated: show the current state
        setAcknowledged(false);
        load();
      }
    } finally {
      setBusy(false);
    }
  }

  async function download(path, filename) {
    try {
      await downloadFile(path, filename);
    } catch (err) {
      toast.error(err.message);
    }
  }

  if (error) return <section className="panel"><ErrorMessage>{error}</ErrorMessage><button className="button button-quiet" onClick={onClose}>← All runs</button></section>;
  if (!run) return <div className="loading-row"><span className="spinner" />Loading payroll…</div>;
  const draft = run.status === "draft";
  return (
    <div>
      <section className="panel">
        <div className="list-toolbar">
          <div>
            <button className="text-link" onClick={onClose}>← All runs</button>
            <h2>{monthLabel(run.month)} <RunStatus status={run.status} /></h2>
            <p className="muted">{draft ? `Calculated ${new Date(run.calculated_at).toLocaleString("en-IN")}.` : `Finalized ${new Date(run.finalized_at).toLocaleString("en-IN")} by ${run.finalized_by}.`}</p>
          </div>
          <div className="filters">
            <button className="button button-quiet" onClick={() => download(`/payroll/runs/${run.id}/export`, `payroll-${run.month}.csv`)}>Export CSV</button>
            {draft && <button className="button button-quiet" disabled={busy} onClick={() => act("recalculate", "Payroll recalculated.")}>Recalculate</button>}
            {draft && <button className="button button-quiet danger-text" disabled={busy} onClick={() => act("delete")}>Delete draft</button>}
            {draft && <button className="button button-primary" disabled={busy || (run.warnings.length > 0 && !acknowledged)} onClick={() => act("finalize", "Payroll finalized. Employees can now see their payslips.")}>Finalize</button>}
          </div>
        </div>
        <div className="metric-grid payroll-totals">
          {[["People paid", run.employee_count], ["Gross", rupees(run.totals.gross)], ["Net pay", rupees(run.totals.net_pay)], ["Employer cost", rupees(run.totals.employer_cost)],
            ["PF (employee)", rupees(run.totals.pf)], ["ESI (employee)", rupees(run.totals.esi)], ["Professional tax", rupees(run.totals.professional_tax)], ["TDS", rupees(run.totals.tds)]]
            .map(([name, value]) => <div className="metric-card" key={name}><span>{name}</span><b>{value}</b></div>)}
        </div>
        {(run.warnings.length > 0 || run.skipped.length > 0) && (
          <div className="payroll-notes">
            {run.warnings.length > 0 && (
              <div>
                <h3>Check before finalizing <span className="count-pill">{run.warnings.length}</span></h3>
                <ul>{run.warnings.map(item => <li key={item}>{item}</li>)}</ul>
                {draft && <label className="inline-check"><input type="checkbox" checked={acknowledged} onChange={e => setAcknowledged(e.target.checked)} /> I have checked these warnings</label>}
              </div>
            )}
            {run.skipped.length > 0 && (
              <div>
                <h3>Not paid in this run <span className="count-pill">{run.skipped.length}</span></h3>
                <ul>{run.skipped.map(item => <li key={item}>{item}</li>)}</ul>
              </div>
            )}
          </div>
        )}
      </section>
      <section className="panel list-panel">
        <div className="table-wrap">
          <table>
            <thead><tr><th>Employee</th><th>Paid days</th><th className="num">Gross</th><th className="num">PF</th><th className="num">ESI</th><th className="num">PT</th><th className="num">TDS</th><th className="num">Net pay</th><th>Payslip</th></tr></thead>
            <tbody>
              {run.payslips.map(slip => (
                <tr key={slip.id}>
                  <td><Link className="text-link" to={`/employees/${slip.employee_id}`}>{slip.full_name}</Link><small className="muted block">{slip.employee_code} · {slip.tax_regime === "new" ? "New regime" : "Old regime"}</small></td>
                  <td>{formatDays(slip.paid_days)} / {slip.days_in_month}{slip.lop_days > 0 && <small className="muted block">LOP {formatDays(slip.lop_days)}</small>}</td>
                  <td className="num">{rupees(slip.gross_earnings)}</td>
                  <td className="num">{rupees(slip.deductions.pf)}</td>
                  <td className="num">{rupees(slip.deductions.esi)}</td>
                  <td className="num">{rupees(slip.deductions.professional_tax)}</td>
                  <td className="num">{rupees(slip.deductions.tds)}</td>
                  <td className="num"><b>{rupees(slip.net_pay)}</b></td>
                  <td><button className="text-link" onClick={() => download(`/payroll/payslips/${slip.id}/pdf`, payslipFilename(slip))}>PDF</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

const SCALARS = [
  ["company_name", "Company name (on payslips)", "text"],
  ["company_address", "Company address", "text"],
  ["basic_percent_of_ctc", "Basic, % of monthly CTC", "number"],
  ["hra_percent_of_basic", "HRA, % of basic", "number"],
  ["pf_rate", "PF rate, % (employee and employer)", "number"],
  ["pf_wage_ceiling", "PF wage ceiling, ₹ per month", "number"],
  ["esi_wage_limit", "ESI applies up to gross, ₹ per month", "number"],
  ["esi_employee_rate", "ESI employee rate, %", "number"],
  ["esi_employer_rate", "ESI employer rate, %", "number"]
];

function Settings() {
  const toast = useToast();
  const [settings, setSettings] = useState(null);
  const [form, setForm] = useState({});
  const [error, setError] = useState("");

  const load = useCallback(() => {
    apiRequest("/payroll/settings").then(result => {
      setSettings(result);
      setForm(Object.fromEntries(SCALARS.map(([key]) => [key, result[key] ?? ""])));
    }).catch(err => setError(err.message));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function save(event) {
    event.preventDefault();
    const body = {};
    for (const [key, , type] of SCALARS) {
      const value = type === "number" ? Number(form[key]) : form[key];
      if (value !== settings[key]) body[key] = value;
    }
    if (Object.keys(body).length === 0) return toast.info("Nothing changed.");
    try {
      await apiRequest("/payroll/settings", { method: "PATCH", body });
      toast.success("Payroll settings saved. Recalculate draft runs to apply them.");
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  if (error) return <ErrorMessage>{error}</ErrorMessage>;
  if (!settings) return <div className="loading-row"><span className="spinner" />Loading settings…</div>;
  return (
    <div>
      <section className="panel">
        <h2>Company and salary structure</h2>
        <form className="form-grid" onSubmit={save} aria-label="Payroll settings">
          {SCALARS.map(([key, text, type]) => (
            <label key={key}>{text}
              <input type={type} step="any" min={type === "number" ? 0 : undefined} required={type === "number" || key === "company_name"} value={form[key]} onChange={e => setForm({ ...form, [key]: e.target.value })} />
            </label>
          ))}
          <div className="form-actions"><button className="button button-primary">Save settings</button></div>
        </form>
      </section>
      <section className="panel">
        <h2>Income tax rules</h2>
        <p className="warning-copy">These are the FY 2025-26 rules (Budget 2025). <b>Check them against the current Budget before running payroll for FY 2026-27</b>; they can be changed through the API (<code>PATCH /payroll/settings</code>).</p>
        <div className="payroll-rule-grid">
          {Object.entries(settings.tax_rules).map(([key, rule]) => (
            <div key={key} className="side-card">
              <h3>{rule.label}</h3>
              <div className="metadata"><span>Standard deduction</span><b>{rupees(rule.standard_deduction)}</b></div>
              <div className="metadata"><span>Rebate (87A)</span><b>up to {rupees(rule.rebate_max)} if taxable ≤ {rupees(rule.rebate_limit)}</b></div>
              <div className="metadata"><span>Cess</span><b>{rule.cess_rate}%</b></div>
              <table className="compact-table">
                <thead><tr><th>Taxable income up to</th><th className="num">Rate</th></tr></thead>
                <tbody>{rule.slabs.map((slab, index) => <tr key={index}><td>{slab.up_to === null ? "Above" : rupees(slab.up_to)}</td><td className="num">{slab.rate}%</td></tr>)}</tbody>
              </table>
            </div>
          ))}
        </div>
      </section>
      <section className="panel">
        <h2>Professional tax by state</h2>
        <p className="muted">Monthly amounts by gross salary. Set each employee's state on their profile.</p>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Code</th><th>State</th><th>Slabs (monthly gross → tax)</th><th>February</th></tr></thead>
            <tbody>
              {Object.entries(settings.professional_tax).map(([code, rule]) => (
                <tr key={code}>
                  <td><b>{code}</b></td>
                  <td>{rule.name}</td>
                  <td>{rule.slabs.length === 0 ? "None" : rule.slabs.map(slab => `${slab.up_to === null ? "above" : `≤ ${rupees(slab.up_to)}`}: ${rupees(slab.amount)}`).join(" · ")}</td>
                  <td>{rule.february_amount === null || rule.february_amount === undefined ? "—" : rupees(rule.february_amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
