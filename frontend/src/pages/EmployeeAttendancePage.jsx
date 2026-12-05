import { useCallback, useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { apiRequest } from "../services/api";
import { ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import { AttendanceCalendar, CalendarLegend, MonthSummaryCards } from "../components/AttendanceCalendar";
import { formatDate } from "../services/employeeOptions";
import { currentMonthIst, formatMinutes, monthTitle, shiftMonth, statusLabel, todayIst } from "../services/attendanceOptions";

const EMPTY_CORRECTION = { check_in: "", check_out: "", status: "", reason: "" };

export default function EmployeeAttendancePage() {
  const { employeeId } = useParams();
  const [params, setParams] = useSearchParams();
  const month = /^\d{4}-\d{2}$/.test(params.get("month") || "") ? params.get("month") : currentMonthIst();
  const toast = useToast();
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState(null);
  const [correction, setCorrection] = useState(EMPTY_CORRECTION);
  const [saving, setSaving] = useState(false);

  const load = useCallback(() => {
    setError("");
    setData(null);  // never show the previous month's calendar under the new month's title
    apiRequest(`/attendance/employees/${employeeId}?month=${month}`).then(setData).catch(err => setError(err.message));
  }, [employeeId, month]);
  useEffect(() => { load(); setSelected(null); }, [load]);

  function selectDay(day) {
    setSelected(day);
    setCorrection({ check_in: day.check_in_time || "", check_out: day.check_out_time || "", status: "", reason: "" });
  }

  async function saveCorrection(event) {
    event.preventDefault();
    setSaving(true);
    try {
      const body = { reason: correction.reason };
      if (correction.check_in) body.check_in = correction.check_in;
      if (correction.check_out) body.check_out = correction.check_out;
      if (correction.status) body.status = correction.status;
      const updated = await apiRequest(`/attendance/employees/${employeeId}/days/${selected.date}`, { method: "PUT", body });
      setData(updated);
      const updatedDay = updated.days.find(day => day.date === selected.date);
      if (updatedDay) selectDay(updatedDay); else { setSelected(null); setCorrection(EMPTY_CORRECTION); }
      toast.success(`Attendance for ${formatDate(selected.date)} corrected.`);
    } catch (err) {
      toast.error(err.message);
    } finally {
      setSaving(false);
    }
  }

  if (error && !data) return <div><Link className="back-link" to="/attendance?view=monthly">← Attendance</Link><ErrorMessage>{error}</ErrorMessage></div>;
  if (!data) return <div className="loading-row"><span className="spinner" />Loading attendance…</div>;

  return (
    <div>
      <Link className="back-link" to="/attendance?view=monthly">← Attendance</Link>
      <div className="detail-heading">
        <div className="candidate-cell">
          <span className="avatar">{data.employee.full_name[0]?.toUpperCase()}</span>
          <span><h1>{data.employee.full_name}</h1><small className="muted">{data.employee.designation || "—"} · {data.employee.department_name || "No department"} · <span className="mono">{data.employee.employee_code}</span></small></span>
        </div>
        <div className="detail-head-actions">
          <Link className="button button-quiet" to={`/employees/${employeeId}`}>Employee profile</Link>
        </div>
      </div>

      <section className="panel">
        <div className="panel-heading month-nav">
          <div><div className="eyebrow">MONTHLY ATTENDANCE</div><h2>{monthTitle(month)}</h2><p className="muted">Click a day to correct it, for example a forgotten check-out.</p></div>
          <div className="filters">
            <button className="button button-quiet button-small" onClick={() => setParams({ month: shiftMonth(month, -1) })}>← Previous</button>
            <button className="button button-quiet button-small" disabled={month >= currentMonthIst()} onClick={() => setParams({ month: shiftMonth(month, 1) })}>Next →</button>
          </div>
        </div>
        <MonthSummaryCards summary={data.summary} />
        <div className="att-layout">
          <div>
            <AttendanceCalendar days={data.days} today={todayIst()} selected={selected?.date} onSelect={selectDay} />
            <CalendarLegend />
          </div>
          {selected && (
            <aside className="panel side-card correction-card" aria-label="Correct attendance">
              <div className="eyebrow">CORRECT {formatDate(selected.date).toUpperCase()}</div>
              <div className="metadata"><span>Currently</span><b>{statusLabel(selected.status)}{selected.is_late ? " · late" : ""}</b></div>
              <div className="metadata"><span>Recorded</span><b>{selected.check_in_time || "—"} → {selected.check_out_time || "—"} ({formatMinutes(selected.work_minutes)})</b></div>
              {selected.corrected && <div className="metadata"><span>Last correction</span><b>{selected.correction_reason}</b></div>}
              <div className="side-divider" />
              <form className="stack-form" onSubmit={saveCorrection}>
                <div className="form-grid">
                  <label>Check-in (IST)<input type="time" value={correction.check_in} onChange={e => setCorrection({ ...correction, check_in: e.target.value })} /></label>
                  <label>Check-out (IST)<input type="time" value={correction.check_out} onChange={e => setCorrection({ ...correction, check_out: e.target.value })} /></label>
                </div>
                <label>Status <small>Leave on "From hours" to work it out from the times</small>
                  <select value={correction.status} onChange={e => setCorrection({ ...correction, status: e.target.value })}>
                    <option value="">From hours</option>
                    <option value="present">Present (full day)</option>
                    <option value="half_day">Half day</option>
                    <option value="absent">Absent</option>
                  </select>
                </label>
                <label>Reason <small>Required, kept in the audit log</small><textarea required minLength="3" maxLength="500" rows="3" value={correction.reason} onChange={e => setCorrection({ ...correction, reason: e.target.value })} placeholder="e.g. Forgot to check out; confirmed by manager" /></label>
                <div className="form-actions">
                  <button type="button" className="button button-quiet" onClick={() => setSelected(null)}>Cancel</button>
                  <button className="button button-primary" disabled={saving}>{saving ? "Saving…" : "Save correction"}</button>
                </div>
              </form>
            </aside>
          )}
        </div>
      </section>
    </div>
  );
}
