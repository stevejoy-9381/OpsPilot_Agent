/**
 * Central allowlist of API / domain field names known to carry untrusted text.
 * Any JSX expression rendering these fields outside UntrustedText.tsx fails
 * the untrusted-render guard test.
 */
export const UNTRUSTED_FIELD_NAMES = [
  'model_note',
  'what_would_change',
  'notes',
  'statement',
  'broker_response',
  'prompt_redacted',
  'response_redacted',
] as const;

export type UntrustedFieldName = (typeof UNTRUSTED_FIELD_NAMES)[number];
