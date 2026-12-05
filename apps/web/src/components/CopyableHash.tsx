import React, { useState } from 'react';
import { Button } from './Button';

export interface CopyableHashProps {
  hash: string;
  shortLength?: number;
  label?: string;
}

/**
 * Displays a short cryptographic hash with on-demand full expansion and copy confirmation.
 */
export const CopyableHash: React.FC<CopyableHashProps> = ({
  hash,
  shortLength = 12,
  label = 'Hash',
}) => {
  const [expanded, setExpanded] = useState(false);
  const [copied, setCopied] = useState(false);

  const isLong = hash.length > shortLength;
  const shown = expanded || !isLong ? hash : `${hash.slice(0, shortLength)}…`;

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(hash);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // clipboard unavailable
    }
  };

  return (
    <span className="row-wrap">
      <code className="mono" title={hash} style={{ wordBreak: 'break-all' }}>
        {shown}
      </code>
      {isLong && (
        <Button
          variant="ghost"
          size="sm"
          onClick={() => setExpanded((v) => !v)}
          aria-label={expanded ? `Hide full ${label}` : `Show full ${label}`}
        >
          {expanded ? 'Shorten' : 'Show full'}
        </Button>
      )}
      <Button
        variant="secondary"
        size="sm"
        onClick={() => void handleCopy()}
        aria-label={`Copy ${label}`}
      >
        {copied ? 'Copied ✓' : 'Copy'}
      </Button>
    </span>
  );
};
