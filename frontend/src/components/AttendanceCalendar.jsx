import { DAY_STATUS, WEEKDAYS, formatDays, formatMinutes, statusLabel } from "../services/attendanceOptions";

/** Month grid (Monday first). Pass onSelect to make past and present days clickable, e.g. for HR corrections. */
export function AttendanceCalendar({ days, selected, onSelect, today }) {
  if (!days?.length) return null;
  const leading = days[0].weekday; // 0 = Monday
  return (
    <div className="att-calendar" role="grid" aria-label="Attendance calendar">
      {WEEKDAYS.map(name => <div className="att-weekday" key={name} role="columnheader">{name}</div>)}
      {Array.from({ length: leading }, (_, index) => <div key={`blank-${index}`} className="att-cell att-blank" />)}
      {days.map(day => {
        const clickable = onSelect && day.status !== "not_employed" && day.date <= today;
        const title = [
          statusLabel(day.status),
          day.holiday_name,
          day.check_in_time && `In ${day.check_in_time}`,
          day.check_out_time && `Out ${day.check_out_time}`,
          day.work_minutes != null && formatMinutes(day.work_minutes),
          day.leave_name && `${day.leave_name}${day.leave_paid === false ? " (unpaid)" : ""}`,
          day.is_late && "Late",
          day.corrected && `Corrected by HR: ${day.correction_reason}`
        ].filter(Boolean).join(" · ");
        const Tag = clickable ? "button" : "div";
        return (
          <Tag
            key={day.date}
            type={clickable ? "button" : undefined}
            role="gridcell"
            title={title}
            aria-label={`${day.date}: ${title}`}
            aria-selected={selected === day.date || undefined}
            className={`att-cell att-${day.status}${day.date === today ? " att-today" : ""}${selected === day.date ? " att-selected" : ""}`}
            onClick={clickable ? () => onSelect(day) : undefined}
          >
            <span className="att-date">{Number(day.date.slice(8))}{day.is_late && <i className="att-late-dot" aria-hidden="true" />}{day.corrected && <i className="att-corrected" aria-hidden="true">✎</i>}</span>
            <b>{day.holiday_name && day.status === "holiday" ? day.holiday_name : day.leave_code ? `${day.leave_code}${day.leave_portion === 0.5 ? " ½" : ""}` : DAY_STATUS[day.status]?.short}</b>
            {day.check_in_time && <small>{day.check_in_time}{day.check_out_time ? `–${day.check_out_time}` : ""}</small>}
          </Tag>
        );
      })}
    </div>
  );
}

export function MonthSummaryCards({ summary }) {
  const cards = [
    ["Working days", summary.working_days, "Excluding weekly offs and holidays"],
    ["Present", summary.present, `${summary.half_day} half day${summary.half_day === 1 ? "" : "s"}`],
    ["Absent", summary.absent, summary.incomplete ? `${summary.incomplete} day(s) missing check-out` : "Days with no attendance"],
    ["Late arrivals", summary.late, "After the start time"],
    ["On leave", formatDays((summary.paid_leave_days || 0) + (summary.unpaid_leave_days || 0)), summary.unpaid_leave_days ? `${formatDays(summary.unpaid_leave_days)} unpaid (counts as LOP)` : "Approved paid leave"],
    ["Loss of pay (LOP)", formatDays(summary.lop_days), "Absent, half days and unpaid leave"],
    ["Paid days", formatDays(summary.paid_days), `Of ${summary.employed_days} days employed this month`]
  ];
  return (
    <section className="att-summary">
      {cards.map(([title, value, caption]) => (
        <article className="metric-card" key={title}><span>{title}</span><strong>{value}</strong><small>{caption}</small></article>
      ))}
    </section>
  );
}

export function CalendarLegend() {
  return (
    <div className="att-legend" aria-label="Legend">
      {["present", "half_day", "absent", "incomplete", "on_leave", "holiday", "weekly_off"].map(status => (
        <span key={status}><i className={`att-swatch att-${status}`} />{statusLabel(status)}</span>
      ))}
      <span><i className="att-late-dot" /> Late</span>
      <span><i className="att-corrected">✎</i> Corrected by HR</span>
    </div>
  );
}
