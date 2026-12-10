const STATE_LABELS = {
  pending: "To do", submitted: "Waiting for HR", rejected: "Rejected", done: "Done", skipped: "Skipped"
};
const day = value => new Date(`${value}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/**
 * One onboarding checklist, task by task. What a person may do comes from the server (can_tick, can_skip,
 * can_reopen), so the same list serves HR, the new joiner and their manager.
 * `renderExtra(task)` adds controls to a task (the new joiner's upload button on document tasks).
 */
export default function OnboardingChecklist({ checklist, busy, onTick, onSkip, onReopen, renderExtra, ownerFilter }) {
  const tasks = ownerFilter ? checklist.tasks.filter(task => ownerFilter.includes(task.owner)) : checklist.tasks;
  const { done, total } = checklist.progress;
  return (
    <div className="onboarding-checklist">
      <div className="onboarding-progress" role="progressbar" aria-label="Checklist progress" aria-valuemin="0" aria-valuemax={total} aria-valuenow={done}>
        <span style={{ width: `${total ? Math.round((done / total) * 100) : 0}%` }} />
      </div>
      <p className="muted">{done} of {total} tasks done{checklist.overdue ? ` · ${checklist.overdue} overdue` : ""}{checklist.status === "completed" ? " · complete" : ""}</p>
      <ul className="onboarding-tasks">
        {tasks.map(task => (
          <li key={task.task_id} className={`onboarding-task${task.overdue ? " onboarding-task-overdue" : ""}`}>
            <div className="onboarding-task-main">
              <b>{task.title}</b>
              <span className="metadata">
                {task.owner_label} · due {day(task.due_date)}{task.overdue ? " · overdue" : ""}
                {task.kind === "document" && task.state === "pending" ? " · done when the document is verified" : ""}
                {task.kind === "account" && task.state === "pending" ? " · done when they sign up" : ""}
                {task.done_by_name ? ` · ${task.state === "skipped" ? "skipped" : "done"} by ${task.done_by_name}` : ""}
              </span>
              {task.note && <span className="metadata">“{task.note}”</span>}
            </div>
            <span className={`badge onb-${task.state}`}>{STATE_LABELS[task.state] || task.state}</span>
            <div className="onboarding-task-actions">
              {renderExtra?.(task)}
              {task.can_tick && onTick && <button type="button" className="button button-small" disabled={busy} onClick={() => onTick(task)}>Mark done</button>}
              {task.can_skip && onSkip && <button type="button" className="button button-small button-quiet" disabled={busy} onClick={() => onSkip(task)}>Skip</button>}
              {task.can_reopen && onReopen && <button type="button" className="button button-small button-quiet" disabled={busy} onClick={() => onReopen(task)}>Reopen</button>}
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
