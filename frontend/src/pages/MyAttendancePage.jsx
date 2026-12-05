import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import { AttendanceCalendar, CalendarLegend, MonthSummaryCards } from "../components/AttendanceCalendar";
import { currentMonthIst, formatMinutes, monthTitle, shiftMonth, statusLabel, todayIst } from "../services/attendanceOptions";

function useIstClock() {
  const format = () => new Intl.DateTimeFormat("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date());
  const [time, setTime] = useState(format);
  useEffect(() => {
    const timer = window.setInterval(() => setTime(format()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return time;
}

export default function MyAttendancePage() {
  const toast = useToast();
  const clock = useIstClock();
  const [today, setToday] = useState(null);
  const [month, setMonth] = useState(currentMonthIst());
  const [calendar, setCalendar] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const loadMonth = useCallback(() => {
    apiRequest(`/me/attendance?month=${month}`).then(setCalendar).catch(err => setError(err.message));
  }, [month]);

  useEffect(() => {
    apiRequest("/me/attendance/today").then(setToday).catch(err => setError(err.message));
  }, []);
  useEffect(() => { setCalendar(null); loadMonth(); }, [loadMonth]);  // month changed: drop the old calendar

  async function mark(action) {
    setBusy(true);
    try {
      const result = await apiRequest(`/me/attendance/${action}`, { method: "POST" });
      setToday(result);
      toast.success(action === "check-in" ? `Checked in at ${result.day.check_in_time} IST.` : `Checked out at ${result.day.check_out_time} IST. Have a good evening!`);
      if (month === currentMonthIst()) loadMonth();
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
    }
  }

  const day = today?.day;
  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">MY ATTENDANCE</div>
          <h1>Attendance<span className="heading-period">.</span></h1>
          <p className="muted">Check in when you start work and check out when you finish. Times are India Standard Time (IST).</p>
        </div>
      </div>
      <ErrorMessage>{error}</ErrorMessage>

      {today && (
        <section className="panel punch-card" aria-label="Today">
          <div className="punch-clock">
            <span className="eyebrow">TODAY · {new Date(`${today.date}T00:00:00`).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })}</span>
            <strong>{clock}</strong>
            <small className="muted">{today.holiday_name ? `Holiday: ${today.holiday_name}` : today.is_working_day ? `Work starts at ${today.work_start} IST` : "Weekly off"}</small>
          </div>
          <div className="punch-status">
            <div className="metadata"><span>Status</span><b><span className={`badge att-badge att-${day.status}`}>{statusLabel(day.status)}</span>{day.is_late && <span className="badge att-badge att-late"> Late</span>}</b></div>
            <div className="metadata"><span>Checked in</span><b>{day.check_in_time ? `${day.check_in_time} IST` : "—"}</b></div>
            <div className="metadata"><span>Checked out</span><b>{day.check_out_time ? `${day.check_out_time} IST` : "—"}</b></div>
            <div className="metadata"><span>Hours worked</span><b>{formatMinutes(day.work_minutes)}</b></div>
          </div>
          <div className="punch-actions">
            {today.can_check_in && <button className="button button-primary punch-button" disabled={busy} onClick={() => mark("check-in")}>{busy ? "Saving…" : "Check in"}</button>}
            {today.can_check_out && <button className="button button-primary punch-button punch-out" disabled={busy} onClick={() => mark("check-out")}>{busy ? "Saving…" : "Check out"}</button>}
            {!today.can_check_in && !today.can_check_out && <p className="muted">{day.check_out_time ? "You're done for today." : day.corrected ? "HR has recorded today's attendance." : "Attendance isn't open for today."}</p>}
          </div>
        </section>
      )}

      {calendar && (
        <section className="panel">
          <div className="panel-heading month-nav">
            <div><div className="eyebrow">MONTH VIEW</div><h2>{monthTitle(month)}</h2></div>
            <div className="filters">
              <button className="button button-quiet button-small" onClick={() => setMonth(shiftMonth(month, -1))}>← Previous</button>
              <button className="button button-quiet button-small" disabled={month >= currentMonthIst()} onClick={() => setMonth(shiftMonth(month, 1))}>Next →</button>
            </div>
          </div>
          <MonthSummaryCards summary={calendar.summary} />
          <AttendanceCalendar days={calendar.days} today={todayIst()} />
          <CalendarLegend />
          <p className="muted small-print">Forgot to check in or out? Ask HR to correct the day. Corrected days show a ✎ mark.</p>
        </section>
      )}
    </div>
  );
}
