import "@/App.css";
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import PayslipEdit from "@/pages/PayslipEdit";
import { Toaster } from "@/components/ui/sonner";
import { AuthProvider, useAuth } from "@/context/AuthContext";
import Layout from "@/components/Layout";
import { ConfirmHost } from "@/components/confirm";
import LoadError from "@/components/LoadError";
import Login from "@/pages/Login";
import Signup from "@/pages/Signup";
import Dashboard from "@/pages/Dashboard";
import Staff from "@/pages/Staff";
import EmployeeProfile from "@/pages/EmployeeProfile";
import Attendance from "@/pages/Attendance";
import Tasks from "@/pages/Tasks";
import MySpace from "@/pages/MySpace";
import Leave from "@/pages/Leave";
import LeaveLog from "@/pages/LeaveLog";
import Payroll from "@/pages/Payroll";
import Payslip from "@/pages/Payslip";
import Settings from "@/pages/Settings";
import Profile from "@/pages/Profile";
import ChatPage from "@/pages/ChatPage";
import PrivacyPolicy from "@/pages/PrivacyPolicy";
import DeleteAccount from "@/pages/DeleteAccount";
import TermsAndConditions from "@/pages/TermsAndConditions";

const isInactiveStaff = (u, e) => !!u && !["admin", "super_admin"].includes(u.role) && e?.status === "Inactive";

function InactiveBanner() {
  const { employee } = useAuth();
  return (
    <div className="mb-4 rounded-xl bg-amber-50 border border-amber-200 px-4 py-3 text-sm text-amber-800">
      <b>Your account is inactive</b>{employee?.relieving_date ? ` since ${employee.relieving_date}` : ""}. You can view your previous records, but no new updates or actions are available.
    </div>
  );
}

function Protected({ children, roles }) {
  const { user, employee, loading, offline, refresh } = useAuth();
  if (loading)
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#F8F9FA]">
        <div className="w-8 h-8 border-2 border-emerald-500 border-t-transparent rounded-full animate-spin" />
      </div>
    );
  if (!user && offline) return <div className="p-6"><LoadError onRetry={refresh} /></div>;
  if (!user) return <Navigate to="/login" replace />;
  if (roles && !roles.includes(user.role)) return <Navigate to="/" replace />;
  return <Layout>{isInactiveStaff(user, employee) && <InactiveBanner />}{children}</Layout>;
}

import LeaveApprovalPopup from "@/components/LeaveApprovalPopup";
import LeaveDecisionPopup from "@/components/LeaveDecisionPopup";
import StillWorkingPrompt from "@/components/StillWorkingPrompt";

function AppRoutes() {
  const { user, employee } = useAuth();
  const inactive = isInactiveStaff(user, employee);
  return (
    <>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/signup" element={<Signup />} />
        <Route path="/privacy-policy" element={<PrivacyPolicy />} />
        <Route path="/terms-and-conditions" element={<TermsAndConditions />} />
        <Route path="/delete-account" element={<DeleteAccount />} />
        <Route path="/" element={<Protected><Dashboard /></Protected>} />
        <Route path="/staff" element={<Protected roles={["admin", "team_leader", "admin_staff"]}><Staff /></Protected>} />
        <Route path="/staff/:id" element={<Protected roles={["admin", "team_leader", "admin_staff"]}><EmployeeProfile /></Protected>} />
        <Route path="/attendance" element={<Protected><Attendance /></Protected>} />
        <Route path="/tasks" element={<Protected><Tasks /></Protected>} />
        <Route path="/myspace" element={<Protected><MySpace /></Protected>} />
        <Route path="/leave" element={<Protected><Leave /></Protected>} />
        <Route path="/leave-log" element={<Protected roles={["admin", "admin_staff", "super_admin"]}><LeaveLog /></Protected>} />
        <Route path="/payroll" element={<Protected roles={["admin", "team_leader", "admin_staff"]}><Payroll /></Protected>} />
        <Route path="/payroll/:id" element={<Protected roles={["admin", "admin_staff"]}><PayslipEdit /></Protected>} />
        <Route path="/payslip" element={<Protected><Payslip /></Protected>} />
        <Route path="/settings" element={<Protected roles={["admin", "admin_staff"]}><Settings /></Protected>} />
        <Route path="/profile" element={<Protected><Profile /></Protected>} />
        <Route path="/chat" element={<Protected><ChatPage /></Protected>} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
      {!inactive && <LeaveApprovalPopup />}
      {!inactive && <LeaveDecisionPopup />}
      {!inactive && <StillWorkingPrompt />}
    </>
  );
}

export default function App() {
  return (
    <div className="App">
      <AuthProvider>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
        <Toaster position="top-right" richColors />
        <ConfirmHost />
      </AuthProvider>
    </div>
  );
}
