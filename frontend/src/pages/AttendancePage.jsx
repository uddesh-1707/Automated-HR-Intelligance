import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { apiRequest } from "../services/api";
import { useAuth } from "../context/AuthContext";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import { formatDate } from "../services/employeeOptions";
import { WEEKDAYS, currentMonthIst, formatDays, formatMinutes, monthTitle, statusLabel, todayIst } from "../services/attendanceOptions";

const VIEWS = [["daily", "Daily register"], ["monthly", "Monthly summary"], ["setup", "Holidays & rules"]];

export default function AttendancePage() {
  const [params, setParams] = useSearchParams();
  const view = VIEWS.some(([key]) => key === params.get("view")) ? params.get("view") : "daily";
  const [departments, setDepartments] = useState([]);

  useEffect(() => {
    apiRequest("/employees/departments").then(setDepartments).catch(() => setDepartments([]));
  }, []);

  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">TIME & ATTENDANCE</div>
          <h1>Attendance<span className="heading-period">.</span></h1>
          <p className="muted">Employees check in and out on the web. All times are India Standard Time (IST).</p>
        </div>
      </div>
      <div className="view-tabs" role="tablist" aria-label="Attendance views">
        {VIEWS.map(([key, text]) => (
          <button key={key} role="tab" aria-selected={view === key} className={view === key ? "selected" : ""} onClick={() => setParams({ view: key })}>{text}</button>
        ))}
      </div>
      {view === "daily" && <DailyRegister departments={departments} />}
      {view === "monthly" && <MonthlySummary departments={departments} />}
      {view === "setup" && <HolidaysAndRules />}
    </div>
  );
}

function DepartmentSelect({ departments, value, onChange }) {
  return (
    <select aria-label="Filter department" value={value} onChange={e => onChange(e.target.value)}>
      <option value="">All departments</option>
      {departments.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
    </select>
  );
}

function Pagination({ page, total, pageSize, onPage }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  if (pages <= 1) return null;
  return (
    <div className="pagination">
      <button className="button button-quiet button-small" disabled={page <= 1} onClick={() => onPage(page - 1)}>← Previous</button>
      <span>Page {page} of {pages}</span>
      <button className="button button-quiet button-small" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next →</button>
    </div>
  );
}

function DailyRegister({ departments }) {
  const [day, setDay] = useState(todayIst());
  const [department, setDepartment] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const params = new URLSearchParams({ date: day, page: String(page), page_size: "50" });
    if (department) params.set("department_id", department);
    if (status) params.set("status", status);
    setError("");
    apiRequest(`/attendance/daily?${params}`).then(setData).catch(err => setError(err.message));
  }, [day, department, status, page]);

  const counts = data?.counts || {};
  const isToday = day === todayIst();
  const metrics = [
    ["In today", (counts.present || 0) + (counts.checked_in || 0) + (counts.incomplete || 0), `${counts.checked_in || 0} still checked in`, "♙", "green", ""],
    ["Late arrivals", counts.late || 0, "After the start time", "◷", "amber", "late"],
    ["On leave", counts.on_leave || 0, `${counts.half_day_leave || 0} on half-day leave · ${counts.half_day || 0} worked a half day`, "◐", "violet", "on_leave"],
    [isToday ? "Not checked in" : "Absent", isToday ? counts.not_checked_in || 0 : counts.absent || 0, isToday ? "No check-in yet today" : "No attendance recorded", "○", "blue", isToday ? "not_checked_in" : "absent"]
  ];

  return (
    <>
      <ErrorMessage>{error}</ErrorMessage>
      <section className="metric-grid">
        {metrics.map(([title, value, caption, icon, color, filter]) => (
          <button type="button" className={`metric-card metric-button${status === filter && filter ? " selected" : ""}`} key={title} onClick={() => { setStatus(status === filter ? "" : filter); setPage(1); }} disabled={!filter} title={filter ? "Show only these people" : undefined}>
            <div className={`metric-icon ${color}`}>{icon}</div>
            <span>{title}</span><strong>{value}</strong><small>{caption}</small>
          </button>
        ))}
      </section>
      <section className="panel list-panel">
        <div className="list-toolbar">
          <div>
            <h2>{formatDate(day)} <span className="count-pill">{counts.employees ?? 0} people</span></h2>
            <p className="muted">{data?.holiday_name ? `Holiday: ${data.holiday_name}` : data && !data.is_working_day ? "Weekly off" : "Working day"}{status && <> · showing <b>{status === "late" ? "late arrivals" : statusLabel(status).toLowerCase()}</b> <button className="text-link" onClick={() => setStatus("")}>show all</button></>}</p>
          </div>
          <div className="filters">
            <input type="date" aria-label="Date" max={todayIst()} value={day} onChange={e => { setDay(e.target.value || todayIst()); setPage(1); }} />
            <DepartmentSelect departments={departments} value={department} onChange={value => { setDepartment(value); setPage(1); }} />
          </div>
        </div>
        {!data ? (
          <div className="loading-row"><span className="spinner" />Loading register…</div>
        ) : data.items.length === 0 ? (
          <EmptyState title="Nobody to show">No employees match these filters for this date.</EmptyState>
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Employee</th><th>Department</th><th>Status</th><th>Check-in</th><th>Check-out</th><th>Hours</th><th></th></tr></thead>
              <tbody>
                {data.items.map(({ employee, day: record }) => (
                  <tr key={employee.id}>
                    <td><Link className="candidate-cell" to={`/attendance/${employee.id}?month=${day.slice(0, 7)}`}><span className="avatar avatar-table">{employee.full_name[0]?.toUpperCase()}</span><span><b>{employee.full_name}</b><small className="mono">{employee.employee_code}</small></span></Link></td>
                    <td>{employee.department_name || "—"}</td>
                    <td><span className={`badge att-badge att-${record.status}`}>{statusLabel(record.status)}</span>{record.is_late && <span className="badge att-badge att-late">Late</span>}{record.corrected && <span className="att-corrected" title={record.correction_reason}> ✎</span>}</td>
                    <td>{record.check_in_time || "—"}</td>
                    <td>{record.check_out_time || "—"}</td>
                    <td>{formatMinutes(record.work_minutes)}</td>
                    <td><Link className="row-link" to={`/attendance/${employee.id}?month=${day.slice(0, 7)}`} aria-label={`Open ${employee.full_name}'s attendance`}>›</Link></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data && <Pagination page={page} total={data.total} pageSize={data.page_size} onPage={setPage} />}
      </section>
    </>
  );
}

function MonthlySummary({ departments }) {
  const [month, setMonth] = useState(currentMonthIst());
  const [department, setDepartment] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const params = new URLSearchParams({ month, page: String(page), page_size: "50" });
    if (department) params.set("department_id", department);
    if (q.trim()) params.set("q", q.trim());
    const timer = window.setTimeout(() => {
      setError("");
      apiRequest(`/attendance/monthly?${params}`).then(setData).catch(err => setError(err.message));
    }, 250);
    return () => window.clearTimeout(timer);
  }, [month, department, q, page]);

  return (
    <section className="panel list-panel">
      <ErrorMessage>{error}</ErrorMessage>
      <div className="list-toolbar">
        <div><h2>{monthTitle(month)} <span className="count-pill">{data?.total ?? 0}</span></h2><p className="muted">Loss of pay (LOP) = absent working days + ½ of each half day. Payroll uses the paid days.</p></div>
        <div className="filters">
          <form className="search-box" onSubmit={e => e.preventDefault()}><span>⌕</span><input aria-label="Search employees" placeholder="Search people" value={q} onChange={e => { setQ(e.target.value); setPage(1); }} /></form>
          <input type="month" aria-label="Month" max={currentMonthIst()} value={month} onChange={e => { setMonth(e.target.value || currentMonthIst()); setPage(1); }} />
          <DepartmentSelect departments={departments} value={department} onChange={value => { setDepartment(value); setPage(1); }} />
        </div>
      </div>
      {!data ? (
        <div className="loading-row"><span className="spinner" />Calculating…</div>
      ) : data.items.length === 0 ? (
        <EmptyState title="No employees in this month">Nobody was employed in the selected month and filters.</EmptyState>
      ) : (
        <div className="table-wrap">
          <table className="numeric-table">
            <thead><tr><th>Employee</th><th>Working days</th><th>Present</th><th>Half days</th><th>Absent</th><th>Leave</th><th>No check-out</th><th>Late</th><th>LOP days</th><th>Paid days</th><th></th></tr></thead>
            <tbody>
              {data.items.map(({ employee, summary }) => (
                <tr key={employee.id}>
                  <td><Link className="candidate-cell" to={`/attendance/${employee.id}?month=${month}`}><span className="avatar avatar-table">{employee.full_name[0]?.toUpperCase()}</span><span><b>{employee.full_name}</b><small>{employee.department_name || employee.employee_code}</small></span></Link></td>
                  <td>{summary.working_days}</td>
                  <td>{summary.present}</td>
                  <td>{summary.half_day}</td>
                  <td>{summary.absent}</td>
                  <td>{formatDays(summary.paid_leave_days + summary.unpaid_leave_days)}</td>
                  <td>{summary.incomplete ? <span className="badge att-badge att-incomplete">{summary.incomplete} to fix</span> : 0}</td>
                  <td>{summary.late}</td>
                  <td><b className={summary.lop_days ? "lop-value" : ""}>{formatDays(summary.lop_days)}</b></td>
                  <td><b>{formatDays(summary.paid_days)}</b> <small className="muted">/ {summary.employed_days}</small></td>
                  <td><Link className="row-link" to={`/attendance/${employee.id}?month=${month}`} aria-label={`Open ${employee.full_name}'s attendance`}>›</Link></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data && <Pagination page={page} total={data.total} pageSize={data.page_size} onPage={setPage} />}
    </section>
  );
}

function HolidaysAndRules() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const toast = useToast();
  const [year, setYear] = useState(Number(todayIst().slice(0, 4)));
  const [holidays, setHolidays] = useState([]);
  const [newHoliday, setNewHoliday] = useState({ date: "", name: "" });
  const [rules, setRules] = useState(null);
  const [error, setError] = useState("");

  const loadHolidays = useCallback(() => {
    apiRequest(`/attendance/holidays?year=${year}`).then(setHolidays).catch(err => setError(err.message));
  }, [year]);
  useEffect(() => { loadHolidays(); }, [loadHolidays]);
  useEffect(() => {
    apiRequest("/attendance/settings").then(setRules).catch(err => setError(err.message));
  }, []);

  async function addHoliday(event) {
    event.preventDefault();
    try {
      await apiRequest("/attendance/holidays", { method: "POST", body: newHoliday });
      toast.success(`${newHoliday.name} added to the holiday calendar.`);
      setNewHoliday({ date: "", name: "" });
      loadHolidays();
    } catch (err) {
      toast.error(err.message);
    }
  }

  async function removeHoliday(holiday) {
    if (!window.confirm(`Remove ${holiday.name} (${formatDate(holiday.date)})? That day becomes a normal working day again.`)) return;
    try {
      await apiRequest(`/attendance/holidays/${holiday.id}`, { method: "DELETE" });
      toast.success(`${holiday.name} removed.`);
      loadHolidays();
    } catch (err) {
      toast.error(err.message);
    }
  }

  async function saveRules(event) {
    event.preventDefault();
    try {
      const saved = await apiRequest("/attendance/settings", {
        method: "PATCH",
        body: {
          work_start: rules.work_start,
          grace_minutes: Number(rules.grace_minutes),
          full_day_minutes: Math.round(Number(rules.full_day_hours ?? rules.full_day_minutes / 60) * 60),
          half_day_minutes: Math.round(Number(rules.half_day_hours ?? rules.half_day_minutes / 60) * 60),
          working_days: rules.working_days
        }
      });
      setRules(saved);
      toast.success("Attendance rules saved. They apply to all days, including past ones.");
    } catch (err) {
      toast.error(err.message);
    }
  }

  function toggleDay(index) {
    setRules(current => ({
      ...current,
      working_days: current.working_days.includes(index) ? current.working_days.filter(d => d !== index) : [...current.working_days, index].sort()
    }));
  }

  return (
    <div className="detail-grid">
      <section className="panel list-panel">
        <ErrorMessage>{error}</ErrorMessage>
        <div className="list-toolbar">
          <div><h2>Holidays {year} <span className="count-pill">{holidays.length}</span></h2><p className="muted">National holidays are pre-filled. Add your state and festival holidays here.</p></div>
          <div className="filters">
            <button className="button button-quiet button-small" onClick={() => setYear(year - 1)}>← {year - 1}</button>
            <button className="button button-quiet button-small" onClick={() => setYear(year + 1)}>{year + 1} →</button>
          </div>
        </div>
        <form className="holiday-form" onSubmit={addHoliday}>
          <input required type="date" aria-label="Holiday date" value={newHoliday.date} onChange={e => setNewHoliday({ ...newHoliday, date: e.target.value })} />
          <input required minLength="2" maxLength="120" aria-label="Holiday name" placeholder="e.g. Diwali" value={newHoliday.name} onChange={e => setNewHoliday({ ...newHoliday, name: e.target.value })} />
          <button className="button button-primary button-small">Add holiday</button>
        </form>
        {holidays.length === 0 ? (
          <EmptyState title="No holidays this year">Add the first one with the form above.</EmptyState>
        ) : (
          <ul className="holiday-list">
            {holidays.map(item => (
              <li key={item.id}>
                <span className="holiday-date">{formatDate(item.date)}<small>{WEEKDAYS[(new Date(`${item.date}T00:00:00`).getDay() + 6) % 7]}</small></span>
                <b>{item.name}</b>
                <button className="text-link danger-text" onClick={() => removeHoliday(item)}>Remove</button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <aside className="detail-side">
        {rules && (
          <section className="panel side-card">
            <div className="eyebrow">ATTENDANCE RULES</div>
            <p className="muted">{isAdmin ? "Only administrators can change these." : "Only administrators can change these rules."}</p>
            <form className="stack-form" onSubmit={saveRules}>
              <fieldset disabled={!isAdmin} className="plain-fieldset stack-form">
                <label>Work starts at (IST)<input type="time" required value={rules.work_start} onChange={e => setRules({ ...rules, work_start: e.target.value })} /></label>
                <label>Grace period (minutes before "late")<input type="number" min="0" max="120" value={rules.grace_minutes} onChange={e => setRules({ ...rules, grace_minutes: e.target.value })} /></label>
                <label>Full day (hours)<input type="number" min="1" max="24" step="0.5" value={rules.full_day_hours ?? rules.full_day_minutes / 60} onChange={e => setRules({ ...rules, full_day_hours: e.target.value })} /></label>
                <label>Half day (hours)<input type="number" min="0.5" max="24" step="0.5" value={rules.half_day_hours ?? rules.half_day_minutes / 60} onChange={e => setRules({ ...rules, half_day_hours: e.target.value })} /></label>
                <div className="weekday-picker" role="group" aria-label="Working days">
                  {WEEKDAYS.map((name, index) => (
                    <button type="button" key={name} aria-pressed={rules.working_days.includes(index)} className={rules.working_days.includes(index) ? "selected" : ""} onClick={() => toggleDay(index)}>{name}</button>
                  ))}
                </div>
              </fieldset>
              {isAdmin && <button className="button button-primary">Save rules</button>}
            </form>
            <div className="side-divider" />
            <small className="muted">Less than a half day counts as absent. Changes apply everywhere attendance is shown, including past months.</small>
          </section>
        )}
      </aside>
    </div>
  );
}
