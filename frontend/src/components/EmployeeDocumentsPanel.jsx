import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { downloadFile } from "../services/download";
import { todayIst } from "../services/attendanceOptions";
import { EmptyState, ErrorMessage } from "./Feedback";
import { useToast } from "./Toast";
import { DocumentTable, UploadForm } from "./DocumentWidgets";

/** HR view of one employee's documents: current ones, upload, new versions, archive. */
export default function EmployeeDocumentsPanel({ employeeId, readOnly }) {
  const toast = useToast();
  const today = todayIst();
  const [types, setTypes] = useState([]);
  const [data, setData] = useState(null);
  const [showHistory, setShowHistory] = useState(false);
  const [replacing, setReplacing] = useState(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    apiRequest(`/documents?employee_id=${employeeId}&status=${showHistory ? "all" : "current"}&page_size=100`)
      .then(setData).catch(err => setError(err.message));
  }, [employeeId, showHistory]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { apiRequest("/documents/types").then(setTypes).catch(err => setError(err.message)); }, []);

  async function upload(body) {
    try {
      await apiRequest(`/documents/employees/${employeeId}`, { method: "POST", body });
      toast.success(replacing ? "New version uploaded." : "Document uploaded.");
      setReplacing(null);
      load();
      return true;
    } catch (err) {
      toast.error(err.message);
      return false;
    }
  }

  async function archive(doc) {
    const reason = window.prompt(`Archive "${doc.title}"? Give a reason:`);
    if (!reason) return;
    try {
      await apiRequest(`/documents/${doc.id}/archive`, { method: "POST", body: { reason } });
      toast.success("Document archived.");
      load();
    } catch (err) {
      toast.error(err.message);
    }
  }

  async function download(doc) {
    try {
      await downloadFile(`/documents/${doc.id}/download`, doc.file.original_name);
    } catch (err) {
      toast.error(err.message);
    }
  }

  const live = doc => ["pending", "verified", "rejected"].includes(doc.status);
  return (
    <section className="panel" aria-label="Employee documents">
      <div className="panel-heading">
        <div><div className="eyebrow">DOCUMENTS</div><h2>Documents <span className="count-pill">{data?.total ?? 0}</span></h2></div>
        <label className="inline-check"><input type="checkbox" checked={showHistory} onChange={e => setShowHistory(e.target.checked)} /> Show replaced and archived</label>
      </div>
      <ErrorMessage>{error}</ErrorMessage>
      {!data ? <div className="loading-row"><span className="spinner" />Loading documents…</div> : data.items.length === 0 ? (
        <EmptyState title="No documents yet">Upload offer letters, contracts and ID proofs here. The employee can also upload from self-service.</EmptyState>
      ) : (
        <DocumentTable documents={data.items} today={today} renderActions={doc => (
          <div className="decision-row">
            <button className="text-link" onClick={() => download(doc)}>Download</button>
            {!readOnly && live(doc) && types.some(t => t.code === doc.type.code) && <button className="text-link" onClick={() => setReplacing(doc)}>New version</button>}
            {!readOnly && live(doc) && <button className="text-link danger-text" onClick={() => archive(doc)}>Archive</button>}
          </div>
        )} />
      )}
      {readOnly ? <p className="muted">This employee has exited, so their documents are read-only.</p> : (
        <UploadForm types={types} today={today} onUpload={upload} replacing={replacing} onCancelReplace={() => setReplacing(null)} />
      )}
    </section>
  );
}
