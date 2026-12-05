import { useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import NotificationBell from "./NotificationBell";
import AgentChat from "./AgentChat";

/** Shell for employee self-service. It has no HR navigation and makes no HR API calls. */
export default function EmployeeLayout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [assistantOpen, setAssistantOpen] = useState(false);

  function signOut() {
    logout();
    navigate("/login");
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand"><span className="brand-mark">H</span><span>HRMS Automated Intelligence<small>EMPLOYEE SELF-SERVICE</small></span></div>
        <div className="nav-label">MY WORKSPACE</div>
        <nav>
          <NavLink to="/" end><span>♙</span> My profile</NavLink>
          <NavLink to="/attendance"><span>◴</span> Attendance</NavLink>
          <NavLink to="/leave"><span>☂</span> Leave</NavLink>
          <NavLink to="/payslips"><span>₹</span> Payslips</NavLink>
        </nav>
        <div className="sidebar-bottom">
          <div className="privacy-note"><span>✦</span><div><b>Your data, your view</b><small>Only you and HR can see your record. Only you and administrators see your salary.</small></div></div>
          <div className="user-card"><div className="avatar">{user?.email?.[0]?.toUpperCase() || "E"}</div><div className="user-info"><b>{user?.email}</b><small>Employee</small></div><button className="icon-button" title="Sign out" aria-label="Sign out" onClick={signOut}>↗</button></div>
        </div>
      </aside>
      <main className="main-shell">
        <header className="topbar"><span className="breadcrumb">Self-service <i>/</i> {user?.email}</span><div className="topbar-user"><NotificationBell /></div></header>
        <div className="page-content"><Outlet /></div>
      </main>
      <div className="assistant-widget" role="complementary" aria-label="HR assistant launcher">
        {assistantOpen && <AgentChat floating onClose={() => setAssistantOpen(false)} />}
        <button
          type="button"
          className={`assistant-launcher${assistantOpen ? " assistant-launcher-open" : ""}`}
          aria-label={assistantOpen ? "Close HR assistant" : "Open HR assistant"}
          aria-expanded={assistantOpen}
          onClick={() => setAssistantOpen(open => !open)}
        >
          {assistantOpen ? <span aria-hidden="true">×</span> : <span className="assistant-launcher-symbol" aria-hidden="true">✦</span>}
        </button>
      </div>
    </div>
  );
}
