import React from 'react';

export type ResolutionKind =
  | 'verified_recovery'
  | 'false_alarm_closed'
  | 'escalated'
  | 'failed'
  | string;

export interface ResolutionBadgeProps {
  resolution: ResolutionKind;
  reason?: string | null;
}

/**
 * Displays run resolution with both icon and text label (never colour alone).
 */
export const ResolutionBadge: React.FC<ResolutionBadgeProps> = ({
  resolution,
  reason,
}) => {
  let className = 'status-completed';
  let icon = '✓✓';
  let label = resolution;

  if (resolution === 'verified_recovery' || resolution === 'recovered') {
    className = 'status-completed';
    icon = '✓✓';
    label = 'verified_recovery';
  } else if (resolution === 'false_alarm_closed') {
    className = 'status-false-alarm';
    icon = 'ⓘ✓';
    label = 'false_alarm_closed';
  } else if (resolution === 'escalated') {
    className = 'status-escalated';
    icon = '▲';
    label = reason ? `escalated (${reason})` : 'escalated';
  } else if (resolution === 'failed') {
    className = 'status-failed';
    icon = '✕';
    label = reason ? `failed (${reason})` : 'failed';
  }

  return (
    <span
      className={`status-badge ${className}`}
      aria-label={`Resolution: ${label}`}
    >
      <span aria-hidden="true">{icon}</span>
      <span>{label}</span>
    </span>
  );
};
