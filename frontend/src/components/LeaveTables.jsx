import { formatBalance, formatDayCount, formatLeaveDates, leaveStatusLabel } from "../services/leaveOptions";

// due_at is a UTC instant: show it as the IST day and time it moves on (never the UTC day).
const IST_DUE = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" });

export function formatDueAt(value) {
  return IST_DUE.format(new Date(value));
}

const STEP_TEXT = { waiting: "Not yet", pending: "Waiting", approved: "Approved", rejected: "Rejected", skipped: "Skipped", escalated: "Moved on" };

/** Who decides at each level, and what happened there (skips and overrides say why). */
export function ApprovalTrail({ steps }) {
  if (!steps?.length) return null;
  return (
    <ol className="approval-trail" aria-label="Approval steps">
      {steps.map((step, index) => (
        <li key={index} className={`approval-step step-${step.status}`}>
          <b>{step.label}{step.fallback ? " (no one else could approve)" : ""}</b>
          <span>
            {step.approver_name ? `${step.approver_name} · ` : ""}{STEP_TEXT[step.status] || step.status}
            {step.override && " · HR override"}
            {step.on_behalf_of && ` · by ${step.decided_by} for ${step.on_behalf_of}`}
            {!step.on_behalf_of && step.decided_by && ` · ${step.decided_by}`}
            {step.skip_reason && ` · ${step.skip_reason}`}
            {step.due_at && ` · moves on after ${formatDueAt(step.due_at)} IST`}
          </span>
          {step.note && <small>“{step.note}”</small>}
        </li>
      ))}
    </ol>
  );
}

export function BalanceCards({ balances }) {
  return (
    <section className="balance-grid" aria-label="Leave balances">
      {balances.map(item => {
        const total = item.entitled === null ? null : item.entitled + item.adjustments;
        const usedShare = total ? Math.min(100, ((item.used + item.pending) / total) * 100) : 0;
        return (
          <article className="balance-card" key={item.leave_type.id} title={item.leave_type.paid ? "Paid leave" : "Unpaid: counts as loss of pay"}>
            <span className="balance-code">{item.leave_type.code}{item.leave_type.paid ? "" : " · UNPAID"}</span>
            <b>{item.leave_type.name}</b>
            <strong>{formatBalance(item.available)}</strong>
            <small>{item.available === null ? `${formatBalance(item.used)} taken this year` : `available of ${formatBalance(total)} · ${formatBalance(item.used)} taken${item.pending ? ` · ${formatBalance(item.pending)} pending` : ""}`}</small>
            {total !== null && <div className="balance-bar" aria-hidden="true"><i style={{ width: `${usedShare}%` }} /></div>}
          </article>
        );
      })}
    </section>
  );
}

export function RequestsTable({ requests, onCancel, showEmployee = false, renderActions }) {
  return (
    <div className="table-wrap">
      <table>
        <thead><tr>{showEmployee && <th>Employee</th>}<th>Type</th><th>Dates</th><th>Days</th><th>Reason</th><th>Status</th><th></th></tr></thead>
        <tbody>
          {requests.map(item => (
            <tr key={item.id}>
              {showEmployee && <td><span className="candidate-cell"><span className="avatar avatar-table">{item.employee.full_name[0]?.toUpperCase()}</span><span><b>{item.employee.full_name}</b><small className="mono">{item.employee.employee_code}</small></span></span></td>}
              <td><b>{item.leave_type.code}</b> <small className="muted">{item.leave_type.name}</small></td>
              <td>{formatLeaveDates(item)}</td>
              <td>{formatDayCount(item.days)}</td>
              <td className="reason-cell">{item.reason}{item.decision_note && <small>Note: {item.decision_note}</small>}{item.cancel_reason && <small>Cancelled: {item.cancel_reason}</small>}</td>
              <td>
                <span className={`badge leave-${item.status}`}>{leaveStatusLabel(item.status)}</span>
                {item.overridden && <span className="badge leave-overridden">HR override</span>}
                {item.decided_by && <small className="muted"> by {item.decided_by}</small>}
                {item.waiting_for && <small className="waiting-for">Waiting for {item.waiting_for}</small>}
                {item.approval?.length > 1 || item.approval?.some(step => step.status === "skipped" || step.override) ? (
                  <details className="approval-details"><summary>Approval steps</summary><ApprovalTrail steps={item.approval} /></details>
                ) : null}
              </td>
              <td>{renderActions ? renderActions(item) : item.can_cancel && <button className="text-link danger-text" onClick={() => onCancel(item)}>Cancel</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function DelegationTable({ items, onRevoke, canRevoke = () => true }) {
  return (
    <div className="table-wrap">
      <table>
        <thead><tr><th>Approver</th><th>Decides instead</th><th>From</th><th>To</th><th>Status</th><th /></tr></thead>
        <tbody>
          {items.map(item => (
            <tr key={item.id}>
              <td>{item.delegator.name}</td>
              <td>{item.delegate.name}{item.note && <small className="muted"> · {item.note}</small>}</td>
              <td>{item.start_date}</td>
              <td>{item.end_date}</td>
              <td><span className={`badge delegation-${item.status}`}>{item.status}</span></td>
              <td>{canRevoke(item) && (item.status === "active" || item.status === "scheduled") && <button className="button button-small" onClick={() => onRevoke(item)}>End</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
