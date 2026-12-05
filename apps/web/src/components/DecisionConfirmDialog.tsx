import React, { useEffect, useRef } from 'react';
import { UntrustedText } from './UntrustedText';

interface DecisionConfirmDialogProps {
  isOpen: boolean;
  decision: 'approve' | 'reject';
  action: string;
  service: string | null | undefined;
  targetId: string | null | undefined;
  currentVersion: string | null | undefined;
  targetVersion: string | null | undefined;
  planHash: string;
  expiresAt: string;
  reason: string;
  isSubmitting: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

export const DecisionConfirmDialog: React.FC<DecisionConfirmDialogProps> = ({
  isOpen,
  decision,
  action,
  service,
  targetId,
  currentVersion,
  targetVersion,
  planHash,
  expiresAt,
  reason,
  isSubmitting,
  onConfirm,
  onCancel,
}) => {
  const cancelBtnRef = useRef<HTMLButtonElement>(null);
  const confirmBtnRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!isOpen) return;
    cancelBtnRef.current?.focus();

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !isSubmitting) {
        e.preventDefault();
        onCancel();
      }
      if (e.key === 'Tab') {
        const focusables = [cancelBtnRef.current, confirmBtnRef.current].filter(
          (el): el is HTMLButtonElement => Boolean(el && !el.disabled)
        );
        if (focusables.length === 0) return;
        const first = focusables[0]!;
        const last = focusables[focusables.length - 1]!;
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [isOpen, isSubmitting, onCancel]);

  if (!isOpen) return null;

  const isApprove = decision === 'approve';
  const shortHash = planHash.slice(0, 12);

  return (
    <div className="modal-backdrop" role="presentation">
      <div
        className="modal-dialog stack-md"
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-dialog-title"
      >
        <h2 id="confirm-dialog-title" style={{ margin: 0 }}>
          {isApprove ? 'Confirm Plan Approval' : 'Confirm Plan Rejection'}
        </h2>

        <p style={{ margin: 0 }}>
          {isApprove
            ? 'You are approving this exact recovery plan for isolated broker execution:'
            : 'You are rejecting this recovery plan. The run will transition to escalated:'}
        </p>

        <dl
          style={{
            margin: 0,
            display: 'grid',
            gridTemplateColumns: 'auto 1fr',
            gap: '0.35rem 0.75rem',
          }}
        >
          <dt>
            <strong>Action</strong>
          </dt>
          <dd className="mono" style={{ margin: 0 }}>
            {action}
          </dd>

          <dt>
            <strong>Target</strong>
          </dt>
          <dd className="mono" style={{ margin: 0 }}>
            {service ?? '—'} {targetId ? `(${targetId})` : ''}
          </dd>

          <dt>
            <strong>Version</strong>
          </dt>
          <dd className="mono" style={{ margin: 0 }}>
            {currentVersion ?? '—'} → {targetVersion ?? '(unchanged)'}
          </dd>

          <dt>
            <strong>Plan Hash</strong>
          </dt>
          <dd className="mono" style={{ margin: 0 }} title={planHash}>
            {shortHash}…
          </dd>

          <dt>
            <strong>Expires At</strong>
          </dt>
          <dd className="mono" style={{ margin: 0 }}>
            {expiresAt}
          </dd>
        </dl>

        {reason.trim() && (
          <UntrustedText label="operator input" text={reason} cap={250} />
        )}

        <div className="row-wrap" style={{ justifyContent: 'flex-end' }}>
          <button
            ref={cancelBtnRef}
            type="button"
            className="btn"
            disabled={isSubmitting}
            onClick={onCancel}
          >
            Cancel
          </button>
          <button
            ref={confirmBtnRef}
            type="button"
            className={isApprove ? 'btn btn-primary' : 'btn btn-danger'}
            disabled={isSubmitting}
            onClick={onConfirm}
          >
            {isSubmitting
              ? 'Submitting…'
              : isApprove
                ? 'Confirm Approve'
                : 'Confirm Reject'}
          </button>
        </div>
      </div>
    </div>
  );
};
