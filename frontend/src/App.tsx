import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { Layout } from './components/Layout';
import { ProtectedRoute } from './components/ProtectedRoute';
import { ToastProvider } from './components/Toast';
import { AuthProvider, useAuth } from './context/AuthContext';
import { ArchivedPage } from './pages/ArchivedPage';
import { AttendancePage } from './pages/AttendancePage';
import { AuditLogsPage } from './pages/AuditLogsPage';
import { BatchesPage } from './pages/BatchesPage';
import { DashboardPage } from './pages/DashboardPage';
import { FeeHeadsPage } from './pages/FeeHeadsPage';
import { FeesPage } from './pages/FeesPage';
import { ForgotPasswordPage } from './pages/ForgotPasswordPage';
import { HelpPage } from './pages/HelpPage';
import { LoginPage } from './pages/LoginPage';
import { MessagesPage } from './pages/MessagesPage';
import { RegisterInstitutePage } from './pages/RegisterInstitutePage';
import { ReportsPage } from './pages/ReportsPage';
import { SettingsPage } from './pages/SettingsPage';
import { StudentsPage } from './pages/StudentsPage';
import { SuperAdminPage } from './pages/SuperAdminPage';
import { TeacherDashboardPage } from './pages/TeacherDashboardPage';
import { TeacherStudentsPage } from './pages/TeacherStudentsPage';
import { TestsAndMarksPage } from './pages/TestsAndMarksPage';
import { UsersPage } from './pages/UsersPage';

function RoleHomeRedirect() {
  const { user } = useAuth();
  if (user?.role === 'super_admin') {
    return <Navigate to="/super-admin" replace />;
  }
  if (user?.role === 'teacher') {
    return <Navigate to="/teacher" replace />;
  }
  return <Navigate to="/dashboard" replace />;
}

export function App() {
  return (
    <AuthProvider>
      <ToastProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/forgot-password" element={<ForgotPasswordPage />} />
            <Route path="/register-institute" element={<RegisterInstitutePage />} />
            <Route
              path="/"
              element={
                <ProtectedRoute>
                  <Layout />
                </ProtectedRoute>
              }
            >
              <Route index element={<RoleHomeRedirect />} />
              <Route
                path="super-admin"
                element={
                  <ProtectedRoute allowedRoles={['super_admin']}>
                    <SuperAdminPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="dashboard"
                element={
                  <ProtectedRoute allowedRoles={['admin', 'operator', 'viewer']}>
                    <DashboardPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="attendance"
                element={
                  <ProtectedRoute allowedRoles={['admin', 'operator', 'viewer', 'teacher']}>
                    <AttendancePage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="students"
                element={
                  <ProtectedRoute allowedRoles={['admin', 'operator', 'viewer']}>
                    <StudentsPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="fees"
                element={
                  <ProtectedRoute allowedRoles={['admin', 'operator', 'viewer']}>
                    <FeesPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="fee-heads"
                element={
                  <ProtectedRoute allowedRoles={['admin']}>
                    <FeeHeadsPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="teacher"
                element={
                  <ProtectedRoute allowedRoles={['teacher']}>
                    <TeacherDashboardPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="teacher/students"
                element={
                  <ProtectedRoute allowedRoles={['teacher']}>
                    <TeacherStudentsPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="batches"
                element={
                  <ProtectedRoute allowedRoles={['admin', 'operator', 'viewer']}>
                    <BatchesPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="messages"
                element={
                  <ProtectedRoute allowedRoles={['admin', 'operator', 'viewer']}>
                    <MessagesPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="tests-and-marks"
                element={
                  <ProtectedRoute allowedRoles={['admin', 'operator', 'viewer']}>
                    <TestsAndMarksPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="reports"
                element={
                  <ProtectedRoute allowedRoles={['admin', 'operator', 'viewer']}>
                    <ReportsPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="users"
                element={
                  <ProtectedRoute allowedRoles={['admin']}>
                    <UsersPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="audit-logs"
                element={
                  <ProtectedRoute allowedRoles={['admin']}>
                    <AuditLogsPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="archived"
                element={
                  <ProtectedRoute allowedRoles={['admin', 'operator', 'viewer']}>
                    <ArchivedPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="help"
                element={
                  <ProtectedRoute allowedRoles={['admin', 'operator', 'viewer', 'teacher']}>
                    <HelpPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="settings"
                element={
                  <ProtectedRoute allowedRoles={['admin', 'operator', 'viewer']}>
                    <SettingsPage />
                  </ProtectedRoute>
                }
              />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Route>
          </Routes>
        </BrowserRouter>
      </ToastProvider>
    </AuthProvider>
  );
}

export default App;
