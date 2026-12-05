import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { ApiError, getReadyz } from '../api/client';
import { useAuth } from '../auth/AuthContext';

export const LoginPage: React.FC = () => {
  const { signIn, sessionExpired } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const isSessionExpired =
    sessionExpired || searchParams.get('reason') === 'session_expired';
  const rawReturnTo = searchParams.get('returnTo') ?? '/runs';
  const returnTo =
    rawReturnTo.startsWith('/') && !rawReturnTo.startsWith('//')
      ? rawReturnTo
      : '/runs';

  const readyzQuery = useQuery({
    queryKey: ['readyz'],
    queryFn: getReadyz,
    retry: false,
  });

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await signIn(email, password);
      navigate(returnTo, { replace: true });
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) {
        setError('Too many login attempts. Please wait and try again.');
      } else if (err instanceof ApiError && err.status === 401) {
        setError('Invalid credentials.');
      } else {
        setError(
          err instanceof Error ? err.message : 'Unable to sign in right now.'
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div style={{ maxWidth: '480px', margin: '2rem auto' }} className="stack-md">
      <div className="card stack-md">
        <div>
          <h1 style={{ margin: '0 0 0.25rem' }}>Sign in to OpsPilot</h1>
          <p style={{ margin: 0, color: 'var(--text-secondary)' }}>
            Incident Investigation &amp; Recovery Platform
          </p>
        </div>

        {isSessionExpired && (
          <div className="alert-banner alert-warn" role="status">
            Your session has expired or was revoked. Please sign in again.
          </div>
        )}

        {error && (
          <div className="alert-banner alert-error" role="alert">
            {error}
          </div>
        )}

        <form onSubmit={(e) => void handleSubmit(e)} className="stack-md">
          <div className="stack-sm">
            <label htmlFor="login-email">
              <strong>Email</strong>
            </label>
            <input
              id="login-email"
              type="email"
              className="input"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>

          <div className="stack-sm">
            <label htmlFor="login-password">
              <strong>Password</strong>
            </label>
            <input
              id="login-password"
              type="password"
              className="input"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>

          <button
            type="submit"
            className="btn btn-primary"
            disabled={submitting}
          >
            {submitting ? 'Signing in…' : 'Sign In'}
          </button>
        </form>
      </div>

      <section className="card" aria-label="System Health">
        <h2 style={{ margin: '0 0 0.5rem', fontSize: '1rem' }}>
          System Health
        </h2>
        {readyzQuery.isLoading && <p style={{ margin: 0 }}>Checking status…</p>}
        {readyzQuery.isError && (
          <p style={{ margin: 0 }} role="alert">
            Status unavailable
          </p>
        )}
        {readyzQuery.data && (
          <div className="row-wrap" style={{ fontSize: '0.875rem' }}>
            <span>
              Overall:{' '}
              <strong data-testid="overall-status">
                {readyzQuery.data.status}
              </strong>
            </span>
            <span>
              Postgres:{' '}
              <strong data-testid="postgres-status">
                {readyzQuery.data.components.postgres}
              </strong>
            </span>
            <span>
              Redis:{' '}
              <strong data-testid="redis-status">
                {readyzQuery.data.components.redis}
              </strong>
            </span>
          </div>
        )}
      </section>
    </div>
  );
};
