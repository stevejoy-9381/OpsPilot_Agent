import React, { useId } from 'react';

export type ButtonVariant = 'primary' | 'secondary' | 'danger' | 'ghost';

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: 'sm' | 'md';
  loading?: boolean;
  /** Shown as accessible description and visible hint when disabled. */
  disabledReason?: string;
}

/**
 * Accessible button supporting variants, loading state, and disabled-with-reason.
 */
export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  (
    {
      variant = 'secondary',
      size = 'md',
      loading = false,
      disabledReason,
      disabled,
      children,
      className = '',
      type = 'button',
      ...rest
    },
    ref
  ) => {
    const hintId = useId();
    const isDisabled = Boolean(disabled || loading);
    const variantClass = `btn-${variant}`;
    const sizeClass = size === 'sm' ? 'btn-sm' : '';

    return (
      <span className="row-wrap" style={{ display: 'inline-flex' }}>
        <button
          ref={ref}
          type={type}
          disabled={isDisabled}
          aria-busy={loading || undefined}
          aria-describedby={isDisabled && disabledReason ? hintId : undefined}
          title={isDisabled && disabledReason ? disabledReason : rest.title}
          className={`btn ${variantClass} ${sizeClass} ${className}`.trim()}
          {...rest}
        >
          {loading ? 'Working…' : children}
        </button>
        {isDisabled && disabledReason && (
          <span id={hintId} className="btn-hint">
            {disabledReason}
          </span>
        )}
      </span>
    );
  }
);

Button.displayName = 'Button';
