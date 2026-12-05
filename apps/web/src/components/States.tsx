import React from 'react';
import { Button } from './Button';

/** Consistent empty-state message with optional action. */
export const EmptyState: React.FC<{
  title: string;
  description?: string;
  action?: React.ReactNode;
}> = ({ title, description, action }) => (
  <div className="card stack-sm" role="status">
    <strong style={{ fontSize: '1rem' }}>{title}</strong>
    {description && (
      <p style={{ margin: 0, color: 'var(--text-secondary)' }}>{description}</p>
    )}
    {action && <div>{action}</div>}
  </div>
);

/** Consistent error-state banner with optional Retry button. */
export const ErrorState: React.FC<{
  title?: string;
  message: string;
  onRetry?: () => void;
}> = ({ title = 'Unable to load data', message, onRetry }) => (
  <div className="alert-banner alert-error stack-sm" role="alert">
    <strong>{title}</strong>
    <p style={{ margin: 0 }}>{message}</p>
    {onRetry && (
      <div>
        <Button variant="secondary" size="sm" onClick={onRetry}>
          Retry
        </Button>
      </div>
    )}
  </div>
);

/** Accessible loading placeholder respecting prefers-reduced-motion. */
export const Skeleton: React.FC<{
  lines?: number;
  label?: string;
}> = ({ lines = 3, label = 'Loading…' }) => (
  <div className="stack-sm" role="status" aria-label={label}>
    {Array.from({ length: lines }).map((_, idx) => (
      <div
        key={idx}
        className="skeleton"
        style={{ width: idx === lines - 1 ? '65%' : '100%' }}
      />
    ))}
    <span className="sr-only">{label}</span>
  </div>
);
