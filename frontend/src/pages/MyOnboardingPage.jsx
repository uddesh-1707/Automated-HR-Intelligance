import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import OnboardingChecklist from "../components/OnboardingChecklist";
import { useToast } from "../components/Toast";

const longDate = value => new Date(`${value}T00:00:00`).toLocaleDateString(undefined, { dateStyle: "medium" });

/** The new joiner's own checklist (with document uploads), and a manager's tasks for their new joiners. */
export default function MyOnboardingPage() {
  const toast = useToast();
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    apiRequest("/me/onboarding").then(setData).catch(err => setError(err.message));
  }, []);
  useEffect(load, [load]);

  async function run(work, message) {
    setBusy(true);
    try {
      await work();
      toast.success(message);
      load();
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
    }
  }
  const tick = checklist => task => run(
    () => apiRequest(`/me/onboarding/${checklist.id}/tasks/${task.task_id}/complete`, { method: "POST", body: {} }), "Task marked done.");
  function upload(task, file) {
    if (!file) return;
    const body = new FormData();
    body.append("type", task.document_type);
    body.append("file", file);
    run(() => apiRequest("/me/documents", { method: "POST", body }), `${task.document_name} uploaded. HR will verify it.`);
  }
  const uploadButton = task => task.kind === "document" && ["pending", "rejected"].includes(task.state) ? (
    <label className="button button-small onboarding-upload">
      {task.state === "rejected" ? "Upload again" : "Upload"}
      <input type="file" accept=".pdf,.png,.jpg,.jpeg" className="sr-only" aria-label={`Upload ${task.document_name}`} disabled={busy}
        onChange={event => { upload(task, event.target.files?.[0]); event.target.value = ""; }} />
    </label>
  ) : null;

  if (error) return <ErrorMessage>{error}</ErrorMessage>;
  if (!data) return <div className="loading-row"><span className="spinner" />Loading your onboarding…</div>;
  const own = data.onboarding;
  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">ONBOARDING</div>
          <h1>{own ? "Welcome aboard" : "Onboarding"}<span className="heading-period">.</span></h1>
          <p className="muted">{own ? `You join on ${longDate(own.joining_date)}. Upload your documents and tick off your own tasks; HR, IT and your manager handle theirs.` : "Your onboarding checklist and your new joiners' tasks appear here."}</p>
        </div>
      </div>
      {own && (
        <section className="panel" aria-label="My onboarding checklist">
          <OnboardingChecklist checklist={own} busy={busy} onTick={tick(own)} renderExtra={uploadButton} />
          <p className="muted">Files can be PDF, PNG or JPG. Identity and bank documents are seen only by you and administrators.</p>
        </section>
      )}
      {data.team.length > 0 && (
        <section className="panel" aria-labelledby="team-onboarding-title">
          <div className="panel-heading"><div><div className="eyebrow">YOUR NEW JOINERS</div><h2 id="team-onboarding-title">Tasks for you as their manager</h2></div></div>
          {data.team.map(checklist => (
            <div key={checklist.id} className="onboarding-team-member">
              <h3>{checklist.employee_name} <span className="metadata">joins {longDate(checklist.joining_date)}</span></h3>
              <OnboardingChecklist checklist={checklist} busy={busy} onTick={tick(checklist)} ownerFilter={["manager"]} />
            </div>
          ))}
        </section>
      )}
      {!own && !data.team.length && <EmptyState title="Nothing to do here">You have no onboarding checklist, and none of your team is being onboarded.</EmptyState>}
    </div>
  );
}
