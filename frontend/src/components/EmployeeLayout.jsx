import { useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { pageTitle } from "../services/navigation";
import NotificationBell from "./NotificationBell";
import AgentChat from "./AgentChat";

const NAV_GROUPS = [{ items: [
  { to: "/", icon: "♙", label: "My profile" },
  { to: "/attendance", icon: "◴", label: "Attendance" },
  { to: "/leave", icon: "☂", label: "Leave" },
  { to: "/payslips", icon: "₹", label: "Payslips" },
  { to: "/onboarding", icon: "✓", label: "Onboarding" },
] }];

/** Shell for employee self-service. It has no HR navigation and makes no HR API calls. */
export default function EmployeeLayout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [assistantOpen, setAssistantOpen] = useState(false);

  function signOut() {
    logout();
    navigate("/login");
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand"><span className="brand-mark">H</span><span>HRMS Automated Intelligence<small>EMPLOYEE SELF-SERVICE</small></span></div>
        <nav aria-label="Main">
          <div className="nav-group">
            <div className="nav-label">MY WORKSPACE</div>
            {NAV_GROUPS[0].items.map(item => <NavLink key={item.to} to={item.to} end={item.to === "/"} title={item.label}><span aria-hidden="true">{item.icon}</span> {item.label}</NavLink>)}
          </div>
        </nav>
        <div className="sidebar-bottom">
          <div className="privacy-note"><span>✦</span><div><b>Who sees your record</b><small>Only you and HR can see your record. Only you and administrators see your salary.</small></div></div>
          <div className="user-card"><div className="avatar">{user?.email?.[0]?.toUpperCase() || "E"}</div><div className="user-info"><b>{user?.email}</b><small>Employee</small></div></div>
          <button type="button" className="sign-out-button" title="Sign out" onClick={signOut}><span aria-hidden="true">⇥</span><span className="sign-out-label">Sign out</span></button>
        </div>
      </aside>
      <main className="main-shell">
        <header className="topbar"><span className="breadcrumb">Self-service <i>/</i> <b>{pageTitle(location.pathname, NAV_GROUPS)}</b></span><div className="topbar-user"><NotificationBell /></div></header>
        <div className="page-content"><Outlet /></div>
      </main>
      <div className="assistant-widget" role="complementary" aria-label="HR assistant launcher">
        {assistantOpen && <AgentChat floating history onClose={() => setAssistantOpen(false)} />}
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
