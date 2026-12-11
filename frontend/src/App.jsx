import { Navigate, Route, Routes } from "react-router-dom";
import { useAuth } from "./context/AuthContext";
import AppLayout from "./components/AppLayout";
import LoginPage from "./pages/LoginPage";
import SignupPage from "./pages/SignupPage";
import VerifyEmailPage from "./pages/VerifyEmailPage";
import ResetPasswordPage from "./pages/ResetPasswordPage";
import DashboardPage from "./pages/DashboardPage";
import CandidatesPage from "./pages/CandidatesPage";
import CandidateDetailPage from "./pages/CandidateDetailPage";
import InterviewsPage from "./pages/InterviewsPage";
import GoogleSetupPage from "./pages/GoogleSetupPage";
import PublicApplyPage from "./pages/PublicApplyPage";
import EvaluationPage from "./pages/EvaluationPage";
import OfferPage from "./pages/OfferPage";
import ApplicationStatusPage from "./pages/ApplicationStatusPage";
import HiringAnalyticsPage from "./pages/HiringAnalyticsPage";
import EmployeesPage from "./pages/EmployeesPage";
import EmployeeDetailPage from "./pages/EmployeeDetailPage";
import EmployeeLayout from "./components/EmployeeLayout";
import AssistantPage from "./pages/AssistantPage";
import MyProfilePage from "./pages/MyProfilePage";
import MyAttendancePage from "./pages/MyAttendancePage";
import AttendancePage from "./pages/AttendancePage";
import EmployeeAttendancePage from "./pages/EmployeeAttendancePage";
import MyLeavePage from "./pages/MyLeavePage";
import LeavePage from "./pages/LeavePage";
import PayrollPage from "./pages/PayrollPage";
import MyPayslipsPage from "./pages/MyPayslipsPage";
import DocumentsPage from "./pages/DocumentsPage";
import TeamAccessPage from "./pages/TeamAccessPage";
import OnboardingPage from "./pages/OnboardingPage";
import MyOnboardingPage from "./pages/MyOnboardingPage";
import { canManageLeave } from "./services/navigation";

const loadingScreen = <div className="screen-center"><span className="spinner" />Loading your workspace…</div>;

function Protected({ children }) {
  const { user, loading } = useAuth();
  if (loading) return loadingScreen;
  return user ? children : <Navigate to="/login" replace />;
}

export default function App() {
  const { user, loading } = useAuth();
  const publicRoutes = [
    <Route key="apply" path="/apply/:publicToken" element={<PublicApplyPage />} />,
    <Route key="evaluate" path="/evaluate/:token" element={<EvaluationPage />} />,
    <Route key="offer" path="/offer" element={<OfferPage />} />,
    <Route key="status" path="/application-status" element={<ApplicationStatusPage />} />,
    // Works signed in or out: an admin may open the link to check it, and it never signs anyone in.
    <Route key="reset" path="/reset-password" element={<ResetPasswordPage />} />,
  ];
  // Until the saved session is checked we don't know the role, so the role-gated routes below
  // don't exist yet. Wait instead of letting "*" send a reload of /payroll, /team or /payslips to "/".
  if (loading) {
    return (
      <Routes>
        {publicRoutes}
        <Route path="*" element={loadingScreen} />
      </Routes>
    );
  }
  return (
    <Routes>
      <Route path="/login" element={user ? <Navigate to="/" replace /> : <LoginPage />} />
      <Route path="/signup" element={user ? <Navigate to="/" replace /> : <SignupPage />} />
      <Route path="/verify-email" element={user ? <Navigate to="/" replace /> : <VerifyEmailPage />} />
      {publicRoutes}
      {user?.role === "employee" ? (
        // Employees get self-service only; every HR path falls through to "*" and back to their profile.
        <Route path="/" element={<Protected><EmployeeLayout /></Protected>}>
          <Route index element={<MyProfilePage />} />
          <Route path="attendance" element={<MyAttendancePage />} />
          <Route path="leave" element={<MyLeavePage />} />
          <Route path="payslips" element={<MyPayslipsPage />} />
          <Route path="onboarding" element={<MyOnboardingPage />} />
        </Route>
      ) : (
        <Route path="/" element={<Protected><AppLayout /></Protected>}>
          <Route index element={<DashboardPage />} />
          <Route path="recruitment" element={<CandidatesPage />} />
          <Route path="recruitment/:applicationId" element={<CandidateDetailPage />} />
          <Route path="interviews" element={<InterviewsPage />} />
          <Route path="hiring-analytics" element={<HiringAnalyticsPage />} />
          <Route path="employees" element={<EmployeesPage />} />
          <Route path="employees/:employeeId" element={<EmployeeDetailPage />} />
          <Route path="attendance" element={<AttendancePage />} />
          <Route path="attendance/:employeeId" element={<EmployeeAttendancePage />} />
          {canManageLeave(user) && <Route path="leave" element={<LeavePage />} />}
          <Route path="documents" element={<DocumentsPage />} />
          <Route path="onboarding" element={<OnboardingPage />} />
          <Route path="assistant" element={<AssistantPage />} />
          {user?.role === "admin" && <Route path="payroll" element={<PayrollPage />} />}
          {user?.role === "admin" && <Route path="team" element={<TeamAccessPage />} />}
          <Route path="google-forms" element={<GoogleSetupPage />} />
        </Route>
      )}
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
