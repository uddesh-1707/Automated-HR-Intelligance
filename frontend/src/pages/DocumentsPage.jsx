import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { apiRequest } from "../services/api";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import { DocumentTable } from "../components/DocumentWidgets";
import { downloadFile } from "../services/download";
import { todayIst } from "../services/attendanceOptions";
import { DOCUMENT_STATUSES, POLICY_CATEGORIES, uploadBody } from "../services/documentOptions";
import { formatDate } from "../services/employeeOptions";

const VIEWS = [["queue", "Verification queue"], ["all", "All documents"], ["expiring", "Expiring"], ["policies", "Company policies"]];

export default function DocumentsPage() {
  const [params, setParams] = useSearchParams();
  const view = VIEWS.some(([key]) => key === params.get("view")) ? params.get("view") : "queue";
  const [summary, setSummary] = useState(null);
  const refreshSummary = useCallback(() => {
    apiRequest("/documents/summary").then(setSummary).catch(() => setSummary(null));
  }, []);
  useEffect(() => { refreshSummary(); }, [refreshSummary]);

  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">DOCUMENT MANAGEMENT</div>
          <h1>Documents<span className="heading-period">.</span></h1>
          <p className="muted">Employee documents with verification and expiry tracking, and company policies employees acknowledge. Identity and bank documents are visible to administrators only.</p>
        </div>
      </div>
      {summary && (
        <div className="metric-grid document-metrics">
          {[["Waiting for verification", summary.pending_verification, "queue"], ["Expiring in 30 days", summary.expiring_soon, "expiring"], ["Expired", summary.expired, "expiring"]]
            .map(([name, value, target]) => (
              <button key={name} className="metric-card document-metric" onClick={() => setParams({ view: target })}><span>{name}</span><b>{value}</b></button>
            ))}
        </div>
      )}
      <div className="view-tabs" role="tablist" aria-label="Document views">
        {VIEWS.map(([key, text]) => (
          <button key={key} role="tab" aria-selected={view === key} className={view === key ? "selected" : ""} onClick={() => setParams({ view: key })}>{text}</button>
        ))}
      </div>
      {view === "policies" ? <Policies /> : <DocumentList key={view} view={view} onChange={refreshSummary} />}
    </div>
  );
}

function DocumentList({ view, onChange }) {
  const toast = useToast();
  const today = todayIst();
  const [types, setTypes] = useState([]);
  const [filters, setFilters] = useState({ status: "current", type: "", q: "" });
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const [notes, setNotes] = useState({});
  const [error, setError] = useState("");

  useEffect(() => { apiRequest("/documents/types").then(setTypes).catch(err => setError(err.message)); }, []);

  const load = useCallback(() => {
    const params = new URLSearchParams({ page: String(page), page_size: "25" });
    if (view === "queue") params.set("status", "pending");
    if (view === "expiring") params.set("expiring_within", "30");
    if (view === "all") {
      params.set("status", filters.status);
      if (filters.type) params.set("type", filters.type);
    }
    if (filters.q.trim()) params.set("q", filters.q.trim());
    apiRequest(`/documents?${params}`).then(setData).catch(err => setError(err.message));
  }, [view, filters, page]);
  useEffect(() => {
    const timer = window.setTimeout(load, 250);
    return () => window.clearTimeout(timer);
  }, [load]);

  async function act(doc, path, body, message) {
    try {
      await apiRequest(`/documents/${doc.id}/${path}`, { method: "POST", body });
      toast.success(message);
      load();
      onChange();
    } catch (err) {
      toast.error(err.message);
    }
  }

  function archive(doc) {
    const reason = window.prompt(`Archive "${doc.title}" for ${doc.employee.full_name}? Give a reason:`);
    if (reason) act(doc, "archive", { reason }, "Document archived.");
  }

  async function download(doc) {
    try {
      await downloadFile(`/documents/${doc.id}/download`, doc.file.original_name);
    } catch (err) {
      toast.error(err.message);
    }
  }

  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  const empty = { queue: ["Nothing to verify", "Documents employees upload appear here for checking."],
    expiring: ["Nothing expiring soon", "Documents that have expired or expire in the next 30 days appear here."],
    all: ["No documents", "Try another filter, or upload from an employee's page."] }[view];
  return (
    <section className="panel list-panel">
      <ErrorMessage>{error}</ErrorMessage>
      <div className="list-toolbar">
        <div><h2>{VIEWS.find(([key]) => key === view)[1]} <span className="count-pill">{data?.total ?? 0}</span></h2></div>
        <div className="filters">
          {view === "all" && (
            <>
              <select aria-label="Status" value={filters.status} onChange={e => { setFilters({ ...filters, status: e.target.value }); setPage(1); }}>
                <option value="current">Current</option>
                {DOCUMENT_STATUSES.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
                <option value="all">Everything</option>
              </select>
              <select aria-label="Type" value={filters.type} onChange={e => { setFilters({ ...filters, type: e.target.value }); setPage(1); }}>
                <option value="">All types</option>
                {types.map(item => <option key={item.code} value={item.code}>{item.name}</option>)}
              </select>
            </>
          )}
          <form className="search-box" onSubmit={e => e.preventDefault()}><span>⌕</span><input aria-label="Search documents" placeholder="Search people or titles" value={filters.q} onChange={e => { setFilters({ ...filters, q: e.target.value }); setPage(1); }} /></form>
        </div>
      </div>
      {!data ? <div className="loading-row"><span className="spinner" />Loading documents…</div> : data.items.length === 0 ? (
        <EmptyState title={empty[0]}>{empty[1]}</EmptyState>
      ) : (
        <DocumentTable documents={data.items} showEmployee today={today} renderActions={doc => (
          <div className="decision-row">
            <button className="text-link" onClick={() => download(doc)}>Download</button>
            <Link className="text-link" to={`/employees/${doc.employee.id}`}>Profile</Link>
            {doc.status === "pending" && (
              <>
                <input aria-label={`Note for ${doc.title}`} placeholder="Note (required to reject)" value={notes[doc.id] || ""} onChange={e => setNotes({ ...notes, [doc.id]: e.target.value })} />
                <button className="button button-primary button-small" onClick={() => act(doc, "review", { decision: "verify", note: notes[doc.id] || null }, `${doc.title} verified.`)}>Verify</button>
                <button className="button button-quiet button-small" onClick={() => act(doc, "review", { decision: "reject", note: notes[doc.id] || null }, `${doc.title} rejected.`)}>Reject</button>
              </>
            )}
            {["pending", "verified", "rejected"].includes(doc.status) && view !== "queue" && <button className="text-link danger-text" onClick={() => archive(doc)}>Archive</button>}
          </div>
        )} />
      )}
      {pages > 1 && (
        <div className="pagination">
          <button className="button button-quiet button-small" disabled={page <= 1} onClick={() => setPage(page - 1)}>← Previous</button>
          <span>Page {page} of {pages}</span>
          <button className="button button-quiet button-small" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next →</button>
        </div>
      )}
    </section>
  );
}

const NEW_POLICY = { title: "", category: "policy", version_label: "", description: "", requires_acknowledgement: true };

function Policies() {
  const toast = useToast();
  const [data, setData] = useState(null);
  const [showArchived, setShowArchived] = useState(false);
  const [draft, setDraft] = useState(NEW_POLICY);
  const [file, setFile] = useState(null);
  const [inputKey, setInputKey] = useState(0);
  const [tracking, setTracking] = useState(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    apiRequest(`/policies?page_size=50${showArchived ? "&include_archived=true" : ""}`).then(setData).catch(err => setError(err.message));
  }, [showArchived]);
  useEffect(() => { load(); }, [load]);

  async function publish(event) {
    event.preventDefault();
    try {
      await apiRequest("/policies", { method: "POST", body: uploadBody({ ...draft, requires_acknowledgement: String(draft.requires_acknowledgement) }, file) });
      toast.success(`${draft.title} published to employees.`);
      setDraft(NEW_POLICY);
      setFile(null);
      setInputKey(key => key + 1);
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  async function archive(policy) {
    if (!window.confirm(`Archive "${policy.title}"? Employees will no longer see it.`)) return;
    try {
      await apiRequest(`/policies/${policy.id}/archive`, { method: "POST" });
      toast.success("Policy archived.");
      if (tracking?.id === policy.id) setTracking(null);
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  async function download(policy) {
    try {
      await downloadFile(`/policies/${policy.id}/download`, policy.file.original_name);
    } catch (err) {
      toast.error(err.message);
    }
  }

  return (
    <div>
      <section className="panel">
        <h2>Publish a policy</h2>
        <form className="document-upload" onSubmit={publish} aria-label="Publish policy">
          <input required minLength="3" maxLength="160" aria-label="Policy title" placeholder="Title, e.g. Code of conduct" value={draft.title} onChange={e => setDraft({ ...draft, title: e.target.value })} />
          <select aria-label="Category" value={draft.category} onChange={e => setDraft({ ...draft, category: e.target.value })}>
            {POLICY_CATEGORIES.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
          </select>
          <input maxLength="40" aria-label="Version" placeholder="Version, e.g. 2026" value={draft.version_label} onChange={e => setDraft({ ...draft, version_label: e.target.value })} />
          <input maxLength="1000" aria-label="Description" placeholder="Short description (optional)" value={draft.description} onChange={e => setDraft({ ...draft, description: e.target.value })} />
          <label className="inline-check"><input type="checkbox" checked={draft.requires_acknowledgement} onChange={e => setDraft({ ...draft, requires_acknowledgement: e.target.checked })} /> Employees must acknowledge</label>
          <input key={inputKey} required type="file" aria-label="Policy file" accept=".pdf,.docx,.png,.jpg,.jpeg" onChange={e => setFile(e.target.files?.[0] || null)} />
          <button className="button button-primary button-small" disabled={!file}>Publish</button>
        </form>
      </section>
      <section className="panel list-panel">
        <ErrorMessage>{error}</ErrorMessage>
        <div className="list-toolbar">
          <div><h2>Policies <span className="count-pill">{data?.total ?? 0}</span></h2><p className="muted">Acknowledgements count current employees only.</p></div>
          <label className="inline-check"><input type="checkbox" checked={showArchived} onChange={e => setShowArchived(e.target.checked)} /> Show archived</label>
        </div>
        {!data ? <div className="loading-row"><span className="spinner" />Loading policies…</div> : data.items.length === 0 ? (
          <EmptyState title="No policies yet">Publish the employee handbook or a policy above. Employees see it in self-service.</EmptyState>
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Policy</th><th>Published</th><th>Acknowledged</th><th>Actions</th></tr></thead>
              <tbody>
                {data.items.map(policy => (
                  <tr key={policy.id}>
                    <td><b>{policy.title}</b>{policy.version_label && <span className="count-pill">{policy.version_label}</span>}<small className="muted block">{POLICY_CATEGORIES.find(([key]) => key === policy.category)?.[1]}{policy.description ? ` · ${policy.description}` : ""}</small>{policy.status === "archived" && <span className="badge document-archived">Archived</span>}</td>
                    <td>{formatDate(policy.published_at.slice(0, 10))}<small className="muted block">{policy.published_by}</small></td>
                    <td>{policy.requires_acknowledgement ? (
                      <div className="ack-progress" aria-label={`${policy.acknowledged_count} of ${policy.audience_count} acknowledged`}>
                        <span>{policy.acknowledged_count} / {policy.audience_count}</span>
                        <i><b style={{ width: `${policy.audience_count ? Math.round(100 * policy.acknowledged_count / policy.audience_count) : 0}%` }} /></i>
                      </div>
                    ) : <span className="muted">For information</span>}</td>
                    <td><div className="decision-row">
                      <button className="text-link" onClick={() => download(policy)}>Download</button>
                      {policy.requires_acknowledgement && <button className="text-link" onClick={() => setTracking(policy)}>Who hasn't?</button>}
                      {policy.status === "active" && <button className="text-link danger-text" onClick={() => archive(policy)}>Archive</button>}
                    </div></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {tracking && <AcknowledgementList policy={tracking} onClose={() => setTracking(null)} />}
    </div>
  );
}

function AcknowledgementList({ policy, onClose }) {
  const [acknowledged, setAcknowledged] = useState(false);
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    setData(null);
    apiRequest(`/policies/${policy.id}/acknowledgements?acknowledged=${acknowledged}&page=${page}&page_size=25`).then(setData).catch(err => setError(err.message));
  }, [policy.id, acknowledged, page]);
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  return (
    <section className="panel list-panel" aria-label={`Acknowledgements for ${policy.title}`}>
      <ErrorMessage>{error}</ErrorMessage>
      <div className="list-toolbar">
        <div><h2>{policy.title}</h2><p className="muted">Current employees who {acknowledged ? "have" : "have not"} acknowledged it.</p></div>
        <div className="filters">
          <div className="view-tabs" role="tablist" aria-label="Acknowledgement status">
            <button role="tab" aria-selected={!acknowledged} className={!acknowledged ? "selected" : ""} onClick={() => { setAcknowledged(false); setPage(1); }}>Not yet</button>
            <button role="tab" aria-selected={acknowledged} className={acknowledged ? "selected" : ""} onClick={() => { setAcknowledged(true); setPage(1); }}>Acknowledged</button>
          </div>
          <button className="button button-quiet button-small" onClick={onClose}>Close</button>
        </div>
      </div>
      {!data ? <div className="loading-row"><span className="spinner" />Loading…</div> : data.items.length === 0 ? (
        <EmptyState title={acknowledged ? "Nobody yet" : "Everyone has acknowledged"}>{acknowledged ? "Acknowledgements will appear here." : "Nothing to chase."}</EmptyState>
      ) : (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Employee</th><th>Department</th>{acknowledged && <th>Acknowledged</th>}</tr></thead>
            <tbody>
              {data.items.map(row => (
                <tr key={row.employee.id}>
                  <td><Link className="text-link" to={`/employees/${row.employee.id}`}>{row.employee.full_name}</Link><small className="muted block">{row.employee.employee_code}</small></td>
                  <td>{row.department_name || "—"}</td>
                  {acknowledged && <td>{new Date(row.acknowledged_at).toLocaleString("en-IN")}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {pages > 1 && (
        <div className="pagination">
          <button className="button button-quiet button-small" disabled={page <= 1} onClick={() => setPage(page - 1)}>← Previous</button>
          <span>Page {page} of {pages}</span>
          <button className="button button-quiet button-small" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next →</button>
        </div>
      )}
    </section>
  );
}
