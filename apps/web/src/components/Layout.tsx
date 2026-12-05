import React from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useAuth } from '../auth/AuthContext';

export const Layout: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const { user, signOut } = useAuth();
  const navigate = useNavigate();

  const handleLogout = async () => {
    await signOut();
    navigate('/login');
  };

  return (
    <div>
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>
      <header className="topbar">
        <div className="topbar-brand">
          <Link to="/runs" className="topbar-title">
            OpsPilot
          </Link>
          {user && (
            <nav aria-label="Primary">
              <Link to="/runs" className="btn btn-sm">
                Runs
              </Link>
            </nav>
          )}
        </div>
        {user && (
          <div className="topbar-user">
            <span>
              Role: <strong data-testid="current-user-role">{user.role}</strong>
            </span>
            <span className="mono" title={user.tenant_id}>
              Tenant: {user.tenant_id.slice(0, 8)}…
            </span>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => void handleLogout()}
            >
              Sign Out
            </button>
          </div>
        )}
      </header>
      <main id="main-content" className="container">
        {children}
      </main>
    </div>
  );
};
