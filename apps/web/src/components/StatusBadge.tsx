import React from 'react';

interface StatusBadgeProps {
  status: string;
  resolution?: string | null;
  errorCode?: string | null;
}

function getBadgeMeta(
  status: string,
  resolution?: string | null,
  errorCode?: string | null
): {
  className: string;
  icon: string;
  label: string;
} {
  switch (status) {
    case 'queued':
      return { className: 'status-queued', icon: '◷', label: 'Queued' };
    case 'investigating':
      return {
        className: 'status-investigating',
        icon: '⌕',
        label: 'Investigating',
      };
    case 'needs_review':
      return {
        className: 'status-needs_review',
        icon: '⏸',
        label: 'Needs Review',
      };
    case 'approved':
      return { className: 'status-approved', icon: '✓', label: 'Approved' };
    case 'executing':
      return { className: 'status-executing', icon: '▶', label: 'Executing' };
    case 'verifying':
      return { className: 'status-verifying', icon: '🛡', label: 'Verifying' };
    case 'completed': {
      const res = resolution || 'verified_recovery';
      if (res === 'false_alarm_closed') {
        return {
          className: 'status-false-alarm',
          icon: 'ⓘ✓',
          label: 'Completed — false_alarm_closed',
        };
      }
      return {
        className: 'status-completed',
        icon: '✓✓',
        label: `Completed — ${res}`,
      };
    }
    case 'escalated': {
      const reason = errorCode || resolution || 'escalated';
      return {
        className: 'status-escalated',
        icon: '▲',
        label: `Escalated (${reason})`,
      };
    }
    case 'failed': {
      const reason = errorCode || resolution || 'failed';
      return {
        className: 'status-failed',
        icon: '✕',
        label: `Failed (${reason})`,
      };
    }
    default:
      return { className: 'status-queued', icon: '•', label: status };
  }
}

export const StatusBadge: React.FC<StatusBadgeProps> = ({
  status,
  resolution,
  errorCode,
}) => {
  const meta = getBadgeMeta(status, resolution, errorCode);
  return (
    <span
      className={`status-badge ${meta.className}`}
      aria-label={`Status: ${meta.label}`}
    >
      <span aria-hidden="true">{meta.icon}</span>
      <span>{meta.label}</span>
    </span>
  );
};
