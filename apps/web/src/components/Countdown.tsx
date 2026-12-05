import React, { useEffect, useState } from 'react';

export interface CountdownProps {
  expiresAt: string;
}

export function formatRemainingMs(ms: number): string {
  if (ms <= 0) return '00:00 (Expired)';
  const totalSec = Math.floor(ms / 1000);
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

/**
 * Display-only 1-second ticking countdown anchored to an ISO-8601 expiry timestamp.
 * Authoritative expiry enforcement always happens on PostgreSQL clock_timestamp().
 */
export const Countdown: React.FC<CountdownProps> = ({ expiresAt }) => {
  const [nowMs, setNowMs] = useState(() => Date.now());
  const targetMs = Date.parse(expiresAt);

  useEffect(() => {
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [expiresAt]);

  const remaining = targetMs - nowMs;
  const expired = remaining <= 0;

  return (
    <span
      className="mono"
      data-expired={expired ? 'true' : 'false'}
      style={{
        fontWeight: 700,
        color: expired ? 'var(--st-failed-fg)' : 'var(--text-primary)',
      }}
      title={`Expires at ${expiresAt}`}
    >
      {formatRemainingMs(remaining)}
    </span>
  );
};
