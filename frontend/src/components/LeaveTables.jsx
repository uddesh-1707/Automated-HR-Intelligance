import { formatBalance, formatDayCount, formatLeaveDates, leaveStatusLabel } from "../services/leaveOptions";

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
              <td><span className={`badge leave-${item.status}`}>{leaveStatusLabel(item.status)}</span>{item.decided_by && <small className="muted"> by {item.decided_by}</small>}</td>
              <td>{renderActions ? renderActions(item) : item.can_cancel && <button className="text-link danger-text" onClick={() => onCancel(item)}>Cancel</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
