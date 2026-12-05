import React from 'react';

const HAPPY_STEPS = [
  { key: 'queued', label: 'Queued' },
  { key: 'investigating', label: 'Investigating' },
  { key: 'needs_review', label: 'Needs Review' },
  { key: 'approved', label: 'Approved' },
  { key: 'executing', label: 'Executing' },
  { key: 'verifying', label: 'Verifying' },
  { key: 'completed', label: 'Completed' },
] as const;

interface LifecycleStepperProps {
  status: string;
  resolution?: string | null;
  errorCode?: string | null;
}

export const LifecycleStepper: React.FC<LifecycleStepperProps> = ({
  status,
  resolution,
  errorCode,
}) => {
  const isSideBranch = status === 'escalated' || status === 'failed';
  const currentIdx = HAPPY_STEPS.findIndex((s) => s.key === status);

  return (
    <nav aria-label="Run lifecycle progress">
      <ol className="stepper">
        {HAPPY_STEPS.map((step, idx) => {
          let state: 'done' | 'current' | 'upcoming' = 'upcoming';
          if (!isSideBranch) {
            if (status === 'completed') {
              state = 'done';
            } else if (idx < currentIdx) {
              state = 'done';
            } else if (idx === currentIdx) {
              state = 'current';
            }
          }
          const icon =
            state === 'done' ? '✓' : state === 'current' ? '●' : '○';
          const text =
            step.key === 'completed' && status === 'completed'
              ? `Completed (${resolution || 'verified_recovery'})`
              : step.label;

          return (
            <li
              key={step.key}
              className="stepper-item"
              data-state={state}
              aria-current={state === 'current' ? 'step' : undefined}
            >
              <span aria-hidden="true">{icon}</span>
              <span>{text}</span>
            </li>
          );
        })}
        {isSideBranch && (
          <li
            className="stepper-item"
            data-state="halted"
            aria-current="step"
          >
            <span aria-hidden="true">{status === 'failed' ? '✕' : '▲'}</span>
            <span>
              {status === 'failed' ? 'Failed' : 'Escalated'}
              {errorCode ? ` (${errorCode})` : ''}
            </span>
          </li>
        )}
      </ol>
    </nav>
  );
};
