import { useState } from "react";
import { formatDate } from "../services/employeeOptions";
import { ACCEPTED_FILES, expiryText, formatSize, isExpiringSoon, statusLabel, uploadBody } from "../services/documentOptions";

/** Table of employee documents. `renderActions(doc)` adds the last column. */
export function DocumentTable({ documents, showEmployee = false, today, renderActions }) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            {showEmployee && <th>Employee</th>}
            <th>Document</th><th>Status</th><th>Expiry</th><th>Uploaded</th>{renderActions && <th>Actions</th>}
          </tr>
        </thead>
        <tbody>
          {documents.map(doc => (
            <tr key={doc.id}>
              {showEmployee && <td><b>{doc.employee.full_name}</b><small className="muted block">{doc.employee.employee_code}</small></td>}
              <td>
                <b>{doc.title}</b>{doc.version > 1 && <span className="count-pill" title="Version">v{doc.version}</span>}
                <small className="muted block">{doc.type.name} · {doc.file.original_name} · {formatSize(doc.file.size)}</small>
                {doc.review_note && <small className="block document-note">Note: {doc.review_note}</small>}
                {doc.archived_reason && <small className="muted block">Archived: {doc.archived_reason}</small>}
              </td>
              <td><span className={`badge document-${doc.status}`}>{statusLabel(doc.status)}</span>{doc.replaces_id && doc.status === "pending" && <small className="muted block">Replaces an earlier version</small>}</td>
              <td className={doc.expires_on && isExpiringSoon(doc.expires_on, today) ? "document-expiring" : ""}>{expiryText(doc.expires_on, today)}</td>
              <td>{formatDate(doc.uploaded_at.slice(0, 10))}<small className="muted block">{doc.uploaded_by_employee ? "by the employee" : doc.uploaded_by || "by HR"}</small></td>
              {renderActions && <td>{renderActions(doc)}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const BLANK = { type: "", title: "", issued_on: "", expires_on: "" };

/**
 * Upload form. `onUpload(formData)` sends it; when `replacing` is set, the new file becomes the next version of
 * that document (same type).
 */
export function UploadForm({ types, onUpload, replacing = null, onCancelReplace, today, label = "Upload document" }) {
  const [fields, setFields] = useState(BLANK);
  const [file, setFile] = useState(null);
  const [inputKey, setInputKey] = useState(0);
  const [busy, setBusy] = useState(false);
  const type = replacing ? replacing.type : types.find(item => item.code === fields.type);

  async function submit(event) {
    event.preventDefault();
    if (!file || !type) return;
    setBusy(true);
    try {
      const body = uploadBody({
        type: type.code, title: fields.title.trim(), issued_on: fields.issued_on,
        expires_on: type.has_expiry ? fields.expires_on : "", replaces_id: replacing?.id
      }, file);
      const ok = await onUpload(body);
      if (ok !== false) {
        setFields(BLANK);
        setFile(null);
        setInputKey(key => key + 1);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="document-upload" onSubmit={submit} aria-label={replacing ? "Upload a new version" : label}>
      {replacing ? (
        <p className="muted document-replacing">New version of <b>{replacing.title}</b> ({replacing.type.name}) <button type="button" className="text-link" onClick={onCancelReplace}>Cancel</button></p>
      ) : (
        <select required aria-label="Document type" value={fields.type} onChange={e => setFields({ ...fields, type: e.target.value })}>
          <option value="">Document type</option>
          {types.map(item => <option key={item.code} value={item.code}>{item.name}</option>)}
        </select>
      )}
      <input aria-label="Title" placeholder="Title (optional)" maxLength="160" value={fields.title} onChange={e => setFields({ ...fields, title: e.target.value })} />
      <label className="inline-field">Issued<input type="date" aria-label="Issue date" max={today} value={fields.issued_on} onChange={e => setFields({ ...fields, issued_on: e.target.value })} /></label>
      {type?.has_expiry && (
        <label className="inline-field">Expires<input type="date" aria-label="Expiry date" value={fields.expires_on} onChange={e => setFields({ ...fields, expires_on: e.target.value })} /></label>
      )}
      <input key={inputKey} required type="file" aria-label="File" accept={ACCEPTED_FILES} onChange={e => setFile(e.target.files?.[0] || null)} />
      <button className="button button-primary button-small" disabled={busy || !file || !type}>{busy ? "Uploading…" : replacing ? "Upload new version" : "Upload"}</button>
      <small className="muted document-hint">PDF, PNG, JPG or DOCX, up to 10 MB.</small>
    </form>
  );
}
