import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiRequest } from "../services/api";
import { useAuth } from "../context/AuthContext";
import { EmptyState, ErrorMessage } from "../components/Feedback";
import { useToast } from "../components/Toast";
import BarList from "../components/BarList";
import { todayIst } from "../services/attendanceOptions";
import { EMPLOYEE_STATUSES, EMPLOYMENT_TYPES, blankToNull, formatDate, label } from "../services/employeeOptions";

const PAGE_SIZE = 25;
const emptyForm = () => ({
  full_name: "",
  email: "",
  phone: "",
  department_id: "",
  designation: "",
  manager_id: "",
  employment_type: "full_time",
  work_location: "",
  date_of_joining: todayIst(),  // the business date (IST), worked out when the form is reset
  annual_ctc: "",
  currency: "INR"
});

export default function EmployeesPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const toast = useToast();
  const [result, setResult] = useState({ items: [], total: 0, page: 1 });
  const [summary, setSummary] = useState(null);
  const [departments, setDepartments] = useState([]);
  const [managers, setManagers] = useState([]);
  const [filters, setFilters] = useState({ q: "", department_id: "", status: "current", employment_type: "" });
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState(emptyForm);
  const [saving, setSaving] = useState(false);
  const [newDepartment, setNewDepartment] = useState("");

  const loadReferenceData = useCallback(() => {
    Promise.all([
      apiRequest("/employees/summary"),
      apiRequest("/employees/departments"),
      apiRequest("/employees?page_size=100")
    ])
      .then(([counts, departmentList, current]) => {
        setSummary(counts);
        setDepartments(departmentList);
        setManagers(current.items);
      })
      .catch(err => setError(err.message));
  }, []);

  const loadEmployees = useCallback(() => {
    const params = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE), status: filters.status });
    if (filters.q.trim()) params.set("q", filters.q.trim());
    if (filters.department_id) params.set("department_id", filters.department_id);
    if (filters.employment_type) params.set("employment_type", filters.employment_type);
    setLoading(true);
    apiRequest(`/employees?${params}`)
      .then(setResult)
      .catch(err => setError(err.message))
      .finally(() => setLoading(false));
  }, [filters, page]);

  useEffect(() => { loadReferenceData(); }, [loadReferenceData]);
  useEffect(() => {
    const timer = window.setTimeout(loadEmployees, 250); // wait for typing to pause before searching
    return () => window.clearTimeout(timer);
  }, [loadEmployees]);

  function changeFilter(name, value) {
    setFilters(current => ({ ...current, [name]: value }));
    setPage(1);
  }

  function changeForm(event) {
    setForm(current => ({ ...current, [event.target.name]: event.target.value }));
  }

  async function createEmployee(event) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      const created = await apiRequest("/employees", {
        method: "POST",
        body: {
          full_name: form.full_name,
          email: form.email,
          phone: blankToNull(form.phone),
          department_id: blankToNull(form.department_id),
          designation: blankToNull(form.designation),
          manager_id: blankToNull(form.manager_id),
          employment_type: form.employment_type,
          work_location: blankToNull(form.work_location),
          date_of_joining: form.date_of_joining,
          compensation: isAdmin && form.annual_ctc !== "" ? { annual_ctc: Number(form.annual_ctc), currency: form.currency } : null
        }
      });
      toast.success(`${created.full_name} added as ${created.employee_code}.`);
      setForm(emptyForm());
      setShowForm(false);
      loadReferenceData();
      loadEmployees();
    } catch (err) {
      setError(err.message);
      toast.error(err.message);
    } finally {
      setSaving(false);
    }
  }

  async function addDepartment(event) {
    event.preventDefault();
    if (!newDepartment.trim()) return;
    try {
      const created = await apiRequest("/employees/departments", { method: "POST", body: { name: newDepartment } });
      toast.success(`Department "${created.name}" created.`);
      setNewDepartment("");
      loadReferenceData();
    } catch (err) {
      toast.error(err.message);
    }
  }

  async function removeDepartment(department) {
    if (!window.confirm(`Delete the "${department.name}" department?`)) return;
    try {
      await apiRequest(`/employees/departments/${department.id}`, { method: "DELETE" });
      toast.success(`Department "${department.name}" deleted.`);
      loadReferenceData();
    } catch (err) {
      toast.error(err.message);
    }
  }

  const pages = Math.max(1, Math.ceil(result.total / PAGE_SIZE));
  // Departments with nobody in them are left out of the chart; the chips below still list them.
  const headcount = (summary?.by_department || [])
    .filter(item => item.count > 0)
    .sort((a, b) => b.count - a.count)
    .map(item => ({ key: item.department_id || "none", label: item.name, value: item.count }));
  const metrics = [
    ["Current employees", summary ? summary.by_status.active + summary.by_status.on_notice : "—", "Active and on notice", "♙", "blue"],
    ["On notice", summary?.by_status.on_notice ?? "—", "Serving notice period", "◷", "amber"],
    ["Departments", departments.length, "Teams in the organisation", "◫", "violet"],
    ["Former employees", summary?.by_status.exited ?? "—", "Records kept for audit", "↗", "green"]
  ];

  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">PEOPLE DIRECTORY</div>
          <h1>Employees<span className="heading-period">.</span></h1>
          <p className="muted">Search employees, add new hires and manage departments.</p>
        </div>
        <button className="button button-primary" onClick={() => setShowForm(open => !open)}>
          {showForm ? "Close form" : "Add employee"} <span>{showForm ? "×" : "＋"}</span>
        </button>
      </div>
      <ErrorMessage>{error}</ErrorMessage>

      <section className="metric-grid">
        {metrics.map(([title, value, caption, icon, color]) => (
          <article className="metric-card" key={title}>
            <div className={`metric-icon ${color}`}>{icon}</div>
            <span>{title}</span>
            <strong>{value}</strong>
            <small>{caption}</small>
          </article>
        ))}
      </section>

      {headcount.length > 0 && (
        <section className="panel headcount-panel" aria-label="Headcount by department">
          <div className="eyebrow">CURRENT EMPLOYEES</div>
          <h2>Headcount by department</h2>
          <BarList label="Current employees per department" items={headcount} />
        </section>
      )}

      {showForm && (
        <section className="panel detail-form-panel employee-form-panel" aria-label="Add employee">
          <div className="panel-heading"><div><div className="eyebrow">NEW EMPLOYEE</div><h2>Add an employee</h2><p className="muted">An employee code is assigned automatically.</p></div></div>
          <form className="form-grid" onSubmit={createEmployee}>
            <label>Full name<input required name="full_name" maxLength="180" value={form.full_name} onChange={changeForm} /></label>
            <label>Work email<input required type="email" name="email" value={form.email} onChange={changeForm} /></label>
            <label>Phone<input name="phone" maxLength="40" value={form.phone} onChange={changeForm} /></label>
            <label>Designation<input name="designation" maxLength="120" value={form.designation} onChange={changeForm} placeholder="e.g. Backend Engineer" /></label>
            <label>Department
              <select name="department_id" value={form.department_id} onChange={changeForm}>
                <option value="">No department</option>
                {departments.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
            </label>
            <label>Manager
              <select name="manager_id" value={form.manager_id} onChange={changeForm}>
                <option value="">No manager</option>
                {managers.map(item => <option key={item.id} value={item.id}>{item.full_name} · {item.designation || item.employee_code}</option>)}
              </select>
            </label>
            <label>Employment type
              <select name="employment_type" value={form.employment_type} onChange={changeForm}>
                {EMPLOYMENT_TYPES.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
              </select>
            </label>
            <label>Date of joining<input required type="date" name="date_of_joining" value={form.date_of_joining} onChange={changeForm} /></label>
            <label>Work location<input name="work_location" maxLength="180" value={form.work_location} onChange={changeForm} placeholder="e.g. Bengaluru or Remote" /></label>
            {isAdmin && (
              <label>Annual salary (CTC) <small>Visible to administrators only</small>
                <div className="money-input">
                  <select name="currency" value={form.currency} onChange={changeForm} aria-label="Currency"><option>INR</option><option>USD</option><option>EUR</option><option>GBP</option></select>
                  <input type="number" min="0" step="1000" name="annual_ctc" value={form.annual_ctc} onChange={changeForm} aria-label="Annual salary" />
                </div>
              </label>
            )}
            <div className="form-actions full">
              <button type="button" className="button button-quiet" onClick={() => setShowForm(false)}>Cancel</button>
              <button className="button button-primary" disabled={saving}>{saving ? "Saving…" : "Save employee"}</button>
            </div>
          </form>
        </section>
      )}

      <section className="panel department-panel" aria-label="Departments">
        <div className="panel-heading"><div><div className="eyebrow">ORGANISATION</div><h2>Departments <span className="count-pill">{departments.length}</span></h2></div></div>
        <div className="department-chips">
          {departments.map(item => (
            <span className="department-chip" key={item.id}>
              <button type="button" className={filters.department_id === item.id ? "selected" : ""} onClick={() => changeFilter("department_id", filters.department_id === item.id ? "" : item.id)} title="Filter the list by this department">
                {item.name} <b>{item.active_employee_count}</b>
              </button>
              {item.active_employee_count === 0 && <button type="button" className="chip-remove" aria-label={`Delete ${item.name}`} onClick={() => removeDepartment(item)}>×</button>}
            </span>
          ))}
          <form className="department-add" onSubmit={addDepartment}>
            <input aria-label="New department name" placeholder="New department" maxLength="120" value={newDepartment} onChange={e => setNewDepartment(e.target.value)} />
            <button className="button button-quiet button-small">Add</button>
          </form>
        </div>
      </section>

      <section className="panel list-panel">
        <div className="list-toolbar">
          <div><h2>Directory <span className="count-pill">{result.total}</span></h2><p className="muted">Search by name, email, code or designation.</p></div>
          <div className="filters">
            <form className="search-box" onSubmit={e => e.preventDefault()}><span>⌕</span><input aria-label="Search employees" placeholder="Search people" value={filters.q} onChange={e => changeFilter("q", e.target.value)} /></form>
            <select aria-label="Filter department" value={filters.department_id} onChange={e => changeFilter("department_id", e.target.value)}>
              <option value="">All departments</option>
              {departments.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
            <select aria-label="Filter status" value={filters.status} onChange={e => changeFilter("status", e.target.value)}>
              <option value="current">Current staff</option>
              {EMPLOYEE_STATUSES.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
              <option value="all">Everyone</option>
            </select>
            <select aria-label="Filter employment type" value={filters.employment_type} onChange={e => changeFilter("employment_type", e.target.value)}>
              <option value="">All types</option>
              {EMPLOYMENT_TYPES.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
            </select>
          </div>
        </div>
        {loading && !result.items.length ? (
          <div className="loading-row"><span className="spinner" />Loading employees…</div>
        ) : result.items.length === 0 ? (
          <EmptyState title="No employees found">Change the filters, or add your first employee with the button above.</EmptyState>
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Employee</th><th>Code</th><th>Department</th><th>Designation</th><th>Manager</th><th>Type</th><th>Joined</th><th>Status</th><th></th></tr></thead>
              <tbody>
                {result.items.map(item => (
                  <tr key={item.id}>
                    <td><Link className="candidate-cell" to={`/employees/${item.id}`}><span className="avatar avatar-table">{item.full_name[0]?.toUpperCase()}</span><span><b>{item.full_name}</b><small>{item.email}</small></span></Link></td>
                    <td className="mono">{item.employee_code}</td>
                    <td>{item.department_name || "—"}</td>
                    <td>{item.designation || "—"}</td>
                    <td>{item.manager_name || "—"}</td>
                    <td>{label(EMPLOYMENT_TYPES, item.employment_type)}</td>
                    <td>{formatDate(item.date_of_joining)}</td>
                    <td><span className={`badge employee-${item.status}`}>{label(EMPLOYEE_STATUSES, item.status)}</span></td>
                    <td><Link className="row-link" to={`/employees/${item.id}`} aria-label={`Open ${item.full_name}`}>›</Link></td>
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
    </div>
  );
}
