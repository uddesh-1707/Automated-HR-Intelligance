import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useEffect, useState } from "react";
import { useAuth } from "../context/AuthContext";
import { apiRequest } from "../services/api";
import { ROLE_LABELS, canManageLeave, pageTitle } from "../services/navigation";
import RecruitmentAssistant from "./RecruitmentAssistant";
import NotificationBell from "./NotificationBell";

function hrNavGroups(user) {
  const isAdmin = user?.role === "admin";
  // Leave is people data: HR managers and administrators only (recruiters work on hiring).
  const leave = canManageLeave(user) ? [{ to: "/leave", icon: "☂", label: "Leave" }] : [];
  return [
    { items: [{ to: "/", icon: "◫", label: "Overview" }] },
    { label: "HIRING", items: [{ to: "/recruitment", icon: "♙", label: "Recruitment" }, { to: "/interviews", icon: "◷", label: "Interviews" }, { to: "/hiring-analytics", icon: "▥", label: "Hiring analytics" }] },
    { label: "PEOPLE", items: [{ to: "/employees", icon: "♟", label: "People" }, { to: "/onboarding", icon: "✓", label: "Onboarding" }, { to: "/attendance", icon: "◴", label: "Attendance" }, ...leave, { to: "/documents", icon: "▤", label: "Documents" }] },
    { label: "TOOLS", items: [{ to: "/assistant", icon: "✧", label: "HR assistant" }] },
    ...(isAdmin ? [{ label: "ADMIN", items: [{ to: "/payroll", icon: "₹", label: "Payroll" }, { to: "/team", icon: "✉", label: "Team access" }] }] : []),
  ];
}

export default function AppLayout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const navGroups = hrNavGroups(user);
  const [assistantOpen, setAssistantOpen] = useState(false);
  const [jobs, setJobs] = useState([]);
  const [jobsError, setJobsError] = useState("");
  const [jobsLoading, setJobsLoading] = useState(true);

  useEffect(() => {
    let active = true;
    apiRequest("/recruitment/jobs")
      .then(result => {
        if (active) setJobs(result);
      })
      .catch(error => {
        if (active) setJobsError(error.message);
      })
      .finally(() => {
        if (active) setJobsLoading(false);
      });
    return () => { active = false; };
  }, []);

  function signOut() {
    logout();
    navigate("/login");
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand"><span className="brand-mark">H</span><span>HRMS Automated Intelligence<small>HR WORKSPACE</small></span></div>
        <nav aria-label="Main">
          {navGroups.map(group => (
            <div className="nav-group" key={group.label || "home"}>
              {group.label && <div className="nav-label">{group.label}</div>}
              {group.items.map(item => <NavLink key={item.to} to={item.to} end={item.to === "/"} title={item.label}><span aria-hidden="true">{item.icon}</span> {item.label}</NavLink>)}
            </div>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="privacy-note"><span>✦</span><div><b>Who sees candidate data</b><small>Candidate data is visible to your HR team only.</small></div></div>
          <div className="user-card"><div className="avatar">{user?.email?.[0]?.toUpperCase() || "H"}</div><div className="user-info"><b>{user?.email}</b><small>{ROLE_LABELS[user?.role] || "HR"}</small></div></div>
          <button type="button" className="sign-out-button" title="Sign out" onClick={signOut}><span aria-hidden="true">⇥</span><span className="sign-out-label">Sign out</span></button>
        </div>
      </aside>
      <main className="main-shell">
        <header className="topbar"><span className="breadcrumb">HR workspace <i>/</i> <b>{pageTitle(location.pathname, navGroups, { "/google-forms": "Application intake" })}</b></span><div className="topbar-user"><NotificationBell /></div></header>
        <div className="page-content"><Outlet /></div>
      </main>
      <div className="assistant-widget" role="complementary" aria-label="Recruitment assistant launcher">
        <RecruitmentAssistant jobs={jobs} jobsError={jobsError} jobsLoading={jobsLoading} floating isOpen={assistantOpen} onClose={() => setAssistantOpen(false)} />
        <button
          className={`assistant-launcher${assistantOpen ? " assistant-launcher-open" : ""}`}
          type="button"
          aria-label={assistantOpen ? "Close recruitment assistant" : "Open recruitment assistant"}
          aria-expanded={assistantOpen}
          onClick={() => setAssistantOpen(open => !open)}
        >
          {assistantOpen ? <span aria-hidden="true">×</span> : <span className="assistant-launcher-symbol" aria-hidden="true">✦</span>}
        </button>
      </div>
    </div>
  );
}
