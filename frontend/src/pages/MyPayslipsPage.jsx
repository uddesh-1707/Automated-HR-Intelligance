import { useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import { downloadFile, formatDays, monthLabel, payslipFilename, rupees } from "../services/payrollOptions";

const EARNINGS = [["basic", "Basic"], ["hra", "House rent allowance"], ["special_allowance", "Special allowance"]];
const DEDUCTIONS = [["pf", "Provident fund"], ["esi", "ESI"], ["professional_tax", "Professional tax"], ["tds", "Income tax (TDS)"]];

/** Employee self-service: payslips from finalized payroll runs only. */
export default function MyPayslipsPage() {
  const toast = useToast();
  const [data, setData] = useState(null);
  const [page, setPage] = useState(1);
  const [selectedId, setSelectedId] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    apiRequest(`/me/payslips?page=${page}&page_size=24`).then(result => {
      setData(result);
      setSelectedId(result.items[0]?.id ?? null);
    }).catch(err => setError(err.message));
  }, [page]);

  async function download(slip) {
    try {
      await downloadFile(`/me/payslips/${slip.id}/pdf`, payslipFilename(slip));
    } catch (err) {
      toast.error(err.message);
    }
  }

  const slips = data?.items;
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  const slip = slips?.find(item => item.id === selectedId);
  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">SELF-SERVICE</div>
          <h1>My payslips<span className="heading-period">.</span></h1>
          <p className="muted">Payslips appear here once HR finalizes the month's payroll.</p>
        </div>
      </div>
      <ErrorMessage>{error}</ErrorMessage>
      {!slips ? <div className="loading-row"><span className="spinner" />Loading payslips…</div> : slips.length === 0 ? (
        <section className="panel"><EmptyState title="No payslips yet">Your first payslip will show up after payroll for your first month is finalized.</EmptyState></section>
      ) : (
        <div className="payslip-layout">
          <section className="panel list-panel">
            <h2>Months</h2>
            <ul className="payslip-months">
              {slips.map(item => (
                <li key={item.id}>
                  <button className={item.id === selectedId ? "selected" : ""} aria-pressed={item.id === selectedId} onClick={() => setSelectedId(item.id)}>
                    <span>{monthLabel(item.month)}</span><b>{rupees(item.net_pay)}</b>
                  </button>
                </li>
              ))}
            </ul>
            {pages > 1 && (
              <div className="pagination">
                <button className="button button-quiet button-small" disabled={page <= 1} onClick={() => setPage(page - 1)}>← Newer</button>
                <button className="button button-quiet button-small" disabled={page >= pages} onClick={() => setPage(page + 1)}>Older →</button>
              </div>
            )}
          </section>
          {slip && (
            <section className="panel" aria-label={`Payslip for ${monthLabel(slip.month)}`}>
              <div className="panel-heading">
                <div><div className="eyebrow">PAYSLIP</div><h2>{monthLabel(slip.month)}</h2>
                  <p className="muted">Paid days {formatDays(slip.paid_days)} of {slip.days_in_month}{slip.lop_days > 0 ? ` · loss of pay ${formatDays(slip.lop_days)} days` : ""} · {slip.tax_regime === "new" ? "New" : "Old"} tax regime</p>
                </div>
                <button className="button button-primary" onClick={() => download(slip)}>Download PDF</button>
              </div>
              <div className="payslip-net"><span>Net pay</span><b>{rupees(slip.net_pay)}</b></div>
              <div className="payslip-columns">
                <table>
                  <thead><tr><th>Earnings</th><th className="num">Amount</th></tr></thead>
                  <tbody>
                    {EARNINGS.map(([key, text]) => <tr key={key}><td>{text}</td><td className="num">{rupees(slip.earnings[key])}</td></tr>)}
                    <tr className="total-row"><td>Gross earnings</td><td className="num">{rupees(slip.gross_earnings)}</td></tr>
                  </tbody>
                </table>
                <table>
                  <thead><tr><th>Deductions</th><th className="num">Amount</th></tr></thead>
                  <tbody>
                    {DEDUCTIONS.map(([key, text]) => <tr key={key}><td>{text}</td><td className="num">{rupees(slip.deductions[key])}</td></tr>)}
                    <tr className="total-row"><td>Total deductions</td><td className="num">{rupees(slip.total_deductions)}</td></tr>
                  </tbody>
                </table>
              </div>
              <p className="muted">Projected tax for the year: {rupees(slip.tax_projection.annual_tax)} on taxable income of {rupees(slip.tax_projection.taxable_income)}. Your employer also contributed {rupees(slip.employer_contributions.pf)} to PF{slip.employer_contributions.esi ? ` and ${rupees(slip.employer_contributions.esi)} to ESI` : ""}.</p>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
