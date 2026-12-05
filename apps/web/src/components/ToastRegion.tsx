import React from 'react';

export interface ToastMessage {
  id: string;
  kind: 'info' | 'success' | 'error';
  text: string;
}

export interface ToastRegionProps {
  toasts: ToastMessage[];
  onDismiss: (id: string) => void;
}

/** Accessible ARIA live toast region for non-blocking notifications. */
export const ToastRegion: React.FC<ToastRegionProps> = ({
  toasts,
  onDismiss,
}) => (
  <div className="toast-region" aria-live="polite" aria-relevant="additions">
    {toasts.map((t) => (
      <div
        key={t.id}
        className={`toast toast-${t.kind}`}
        role={t.kind === 'error' ? 'alert' : 'status'}
      >
        <span>{t.text}</span>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          aria-label="Dismiss notification"
          onClick={() => onDismiss(t.id)}
        >
          ✕
        </button>
      </div>
    ))}
  </div>
);
