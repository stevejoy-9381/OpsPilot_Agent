import React, { useState } from 'react';

export type UntrustedOrigin =
  | 'untrusted model text'
  | 'operator input'
  | 'quarantined tool output'
  | 'system event (redacted)'
  | string;

export interface UntrustedTextProps {
  /** Origin label displayed visibly (prefixed with "Untrusted " if not already). */
  origin?: UntrustedOrigin;
  /** Alias for origin. */
  label?: UntrustedOrigin;
  text: string | null | undefined;
  /** Maximum characters shown before truncation with an expand control. */
  maxChars?: number;
  /** Alias for maxChars. */
  cap?: number;
  emptyText?: string;
}

// Neutralizes bidi override characters (RLO/LRO/etc.) and zero-width characters.
const BIDI_AND_ZERO_WIDTH_RE = /[\u200B-\u200F\u202A-\u202E\u2066-\u2069\uFEFF]/g;

export function sanitizeUntrustedDisplay(raw: string): string {
  return raw.replace(BIDI_AND_ZERO_WIDTH_RE, '');
}

/**
 * The ONLY permitted component for rendering untrusted strings.
 * Renders strictly as plain text in a <pre>-like element with a visible
 * "Untrusted <origin>" label, never interpreting HTML, markdown, or links.
 */
export const UntrustedText: React.FC<UntrustedTextProps> = ({
  origin,
  label,
  text,
  maxChars,
  cap = 200,
  emptyText = '(none)',
}) => {
  const [expanded, setExpanded] = useState(false);
  const effectiveOrigin = origin ?? label ?? 'model text';
  const visibleLabel = /^untrusted\b/i.test(effectiveOrigin)
    ? effectiveOrigin
    : `Untrusted ${effectiveOrigin}`;
  const limit = maxChars ?? cap;

  const cleaned = sanitizeUntrustedDisplay(text ?? '');
  const isTruncatable = cleaned.length > limit;
  const shown =
    expanded || !isTruncatable ? cleaned : `${cleaned.slice(0, limit)}...`;

  return (
    <div className="untrusted-box" data-origin={visibleLabel}>
      <div className="untrusted-label">{visibleLabel}</div>
      <pre className="untrusted-pre">{cleaned ? shown : emptyText}</pre>
      {isTruncatable && (
        <button
          type="button"
          className="btn btn-sm"
          style={{ marginTop: '0.45rem' }}
          onClick={() => setExpanded((e) => !e)}
        >
          {expanded ? 'Show less' : `Show full text (${cleaned.length} chars)`}
        </button>
      )}
    </div>
  );
};
