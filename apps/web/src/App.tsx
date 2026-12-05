import React, { useCallback } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  BrowserRouter,
  Navigate,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from 'react-router-dom';
import { ApiError } from './api/client';
import { AuthProvider, useAuth } from './auth/AuthContext';
import { Layout } from './components/Layout';
import { ForbiddenPage, NotFoundPage } from './pages/ErrorPages';
import { DevComponentsPage } from './pages/DevComponentsPage';
import { EvidenceViewerPage } from './pages/EvidenceViewerPage';
import { LoginPage } from './pages/LoginPage';
import { RunDetailPage } from './pages/RunDetailPage';
import { RunsListPage } from './pages/RunsListPage';

const RequireAuth: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const { user, loading } = useAuth();
  const location = useLocation();

  if (loading) {
    return <p>Checking session…</p>;
  }
  if (!user) {
    const returnTo = `${location.pathname}${location.search}`;
    return (
      <Navigate
        to={`/login?returnTo=${encodeURIComponent(returnTo)}`}
        replace
      />
    );
  }
  return <>{children}</>;
};

const AppRoutes: React.FC = () => {
  const navigate = useNavigate();
  const location = useLocation();

  const handleSessionExpired = useCallback(() => {
    const returnTo = `${location.pathname}${location.search}`;
    navigate(
      `/login?reason=session_expired&returnTo=${encodeURIComponent(returnTo)}`,
      { replace: true }
    );
  }, [navigate, location.pathname, location.search]);

  return (
    <AuthProvider onSessionExpired={handleSessionExpired}>
      <Layout>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route
            path="/runs"
            element={
              <RequireAuth>
                <RunsListPage />
              </RequireAuth>
            }
          />
          <Route
            path="/runs/:runId"
            element={
              <RequireAuth>
                <RunDetailPage />
              </RequireAuth>
            }
          />
          <Route
            path="/runs/:runId/evidence/:evidenceId"
            element={
              <RequireAuth>
                <EvidenceViewerPage />
              </RequireAuth>
            }
          />
          {import.meta.env.DEV && (
            <Route path="/dev/components" element={<DevComponentsPage />} />
          )}
          <Route path="/403" element={<ForbiddenPage />} />
          <Route path="/404" element={<NotFoundPage />} />
          <Route path="/" element={<Navigate to="/runs" replace />} />
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </Layout>
    </AuthProvider>
  );
};

export function createAppQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 5000,
        refetchOnWindowFocus: false,
        retry: (count, err) => {
          if (
            err instanceof ApiError &&
            [401, 403, 404, 410].includes(err.status)
          ) {
            return false;
          }
          return count < 2;
        },
      },
    },
  });
}

export const App: React.FC<{ queryClient?: QueryClient }> = ({
  queryClient,
}) => {
  const [client] = React.useState(
    () => queryClient ?? createAppQueryClient()
  );
  return (
    <QueryClientProvider client={client}>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  );
};

export default App;
