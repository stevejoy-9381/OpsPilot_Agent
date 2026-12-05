import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  getLlmCallPayload,
  getRunCost,
  getRunLlmCalls,
  getRunTrace,
} from '../api/client';
import type {
  LLMCallPayloadView,
  LLMCallSummaryView,
  RunCostView,
  TraceSpanView,
} from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { UntrustedText } from '../components';

export interface RunTraceAndCostTabProps {
  runId: string;
  /** Optional preloaded data for deterministic unit tests */
  initialTrace?: { spans: TraceSpanView[]; trace_id: string };
  initialCalls?: LLMCallSummaryView[];
  initialCost?: RunCostView;
}

function formatUsd(raw: string | null | undefined): string {
  if (raw === null || raw === undefined || raw === '') return 'N/A';
  const num = Number(raw);
  if (!Number.isFinite(num)) return 'N/A';
  return `$${num.toFixed(6)}`;
}

function formatDurationMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return '—';
  return `${ms.toFixed(2)} ms`;
}

function safeTimestampMs(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const parsed = Date.parse(iso);
  return Number.isFinite(parsed) ? parsed : null;
}

function isResumedBoundary(
  prevSpan: TraceSpanView | null,
  currSpan: TraceSpanView
): boolean {
  if (currSpan.attributes?.resumed === true || currSpan.name === 'node.resume') {
    if (!prevSpan) return false;
    // Mark boundary on transition into resumed section or after a pause gap
    if (prevSpan.attributes?.resumed !== true) return true;
  }
  if (prevSpan) {
    const prevEnd = safeTimestampMs(prevSpan.ended_at);
    const currStart = safeTimestampMs(currSpan.started_at);
    if (
      prevEnd !== null &&
      currStart !== null &&
      currStart - prevEnd > 1000 &&
      currSpan.attributes?.resumed === true
    ) {
      return true;
    }
  }
  return false;
}

export const RunTraceAndCostTab: React.FC<RunTraceAndCostTabProps> = ({
  runId,
  initialTrace,
  initialCalls,
  initialCost,
}) => {
  const { user } = useAuth();
  const isAdmin = user?.role === 'admin';
  const [selectedPayload, setSelectedPayload] =
    useState<LLMCallPayloadView | null>(null);
  const [payloadError, setPayloadError] = useState<string | null>(null);

  const traceQuery = useQuery({
    queryKey: ['run-trace', runId],
    queryFn: () => getRunTrace(runId),
    enabled: Boolean(runId) && !initialTrace,
  });

  const callsQuery = useQuery({
    queryKey: ['run-llm-calls', runId],
    queryFn: () => getRunLlmCalls(runId),
    enabled: Boolean(runId) && !initialCalls,
  });

  const costQuery = useQuery({
    queryKey: ['run-cost', runId],
    queryFn: () => getRunCost(runId),
    enabled: Boolean(runId) && !initialCost,
  });

  const spans = initialTrace?.spans ?? traceQuery.data?.spans ?? [];
  const traceId = initialTrace?.trace_id ?? traceQuery.data?.trace_id ?? '';
  const llmCalls = initialCalls ?? callsQuery.data ?? [];
  const cost = initialCost ?? costQuery.data;

  // Waterfall timeline bounds
  const startTimes = spans
    .map((s) => safeTimestampMs(s.started_at))
    .filter((t): t is number => t !== null);
  const endTimes = spans
    .map((s) => safeTimestampMs(s.ended_at))
    .filter((t): t is number => t !== null);
  const minStart = startTimes.length > 0 ? Math.min(...startTimes) : 0;
  const maxEnd = endTimes.length > 0 ? Math.max(...endTimes) : 0;
  const totalSpanMs = Math.max(1, maxEnd - minStart);

  const handleLoadPayload = async (callId: string) => {
    setPayloadError(null);
    try {
      const res = await getLlmCallPayload(callId);
      setSelectedPayload(res);
    } catch (err) {
      setPayloadError(
        err instanceof Error ? err.message : 'Failed to load payload'
      );
    }
  };

  return (
    <div className="stack-lg">
      {/* Cost Summary Card */}
      <section className="card stack-md" aria-label="Cost summary">
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'baseline',
            flexWrap: 'wrap',
            gap: '0.5rem',
          }}
        >
          <h2 style={{ margin: 0, fontSize: '1.1rem' }}>Run Cost Summary</h2>
          <span className="mono" style={{ fontSize: 'var(--text-xs)', color: 'var(--text-muted)' }}>
            {cost?.cost_basis_note ?? 'estimate from token usage x price table; not a provider invoice'}
          </span>
        </div>

        {(cost?.usage_incomplete ||
          cost?.billed_cost_usd === null ||
          cost?.notional_cost_usd === null) && (
          <div className="alert alert-warning" role="status">
            <strong>Usage incomplete:</strong> Some token counts or model prices
            were unavailable; missing values are shown as N/A rather than 0.
          </div>
        )}

        {cost ? (
          <dl className="kv-grid">
            <dt>Billed Cost</dt>
            <dd className="mono">{formatUsd(cost.billed_cost_usd)}</dd>
            <dt>Notional List Cost</dt>
            <dd className="mono">{formatUsd(cost.notional_cost_usd)}</dd>
            <dt>Wasted Cost (Errors)</dt>
            <dd className="mono">{formatUsd(cost.wasted_cost_usd)}</dd>
            <dt>Price Table Version</dt>
            <dd className="mono">
              {cost.price_table_version}
              {cost.checked_on ? ` (checked ${cost.checked_on})` : ''}
            </dd>
            <dt>Tokens (in / out / think)</dt>
            <dd className="mono">
              {cost.input_tokens ?? 0} / {cost.output_tokens ?? 0} /{' '}
              {cost.thinking_tokens ?? 0}
            </dd>
            <dt>LLM Calls / Provider Errors</dt>
            <dd className="mono">
              {cost.llm_calls ?? 0} / {cost.provider_errors ?? 0}
            </dd>
          </dl>
        ) : (
          <p style={{ margin: 0, color: 'var(--text-muted)' }}>
            Cost summary unavailable.
          </p>
        )}
      </section>

      {/* Span Waterfall */}
      <section className="card stack-md" aria-label="Span waterfall">
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'baseline',
          }}
        >
          <h2 style={{ margin: 0, fontSize: '1.1rem' }}>
            Trace Waterfall ({spans.length} spans)
          </h2>
          {traceId && (
            <span className="mono" style={{ fontSize: 'var(--text-xs)' }}>
              trace_id={traceId}
            </span>
          )}
        </div>

        {spans.length === 0 ? (
          <p style={{ margin: 0, color: 'var(--text-muted)' }}>
            No spans recorded for this run.
          </p>
        ) : (
          <div className="stack-sm" data-testid="span-waterfall">
            {spans.map((sp, idx) => {
              const prev = idx > 0 ? (spans[idx - 1] ?? null) : null;
              const showRestartDivider = isResumedBoundary(prev, sp);
              const sMs = safeTimestampMs(sp.started_at);
              const eMs = safeTimestampMs(sp.ended_at);
              const leftPct =
                sMs !== null
                  ? Math.max(0, Math.min(98, ((sMs - minStart) / totalSpanMs) * 100))
                  : 0;
              const rawWidthPct =
                sMs !== null && eMs !== null
                  ? ((eMs - sMs) / totalSpanMs) * 100
                  : 2;
              const widthPct = Math.max(2, Math.min(100 - leftPct, rawWidthPct));
              const isErr = sp.status === 'error';

              return (
                <React.Fragment key={sp.span_id}>
                  {showRestartDivider && (
                    <div
                      className="mono"
                      role="separator"
                      style={{
                        borderTop: '2px dashed var(--warning, #d97706)',
                        paddingTop: '0.25rem',
                        marginTop: '0.25rem',
                        fontSize: 'var(--text-xs)',
                        color: 'var(--warning, #b45309)',
                      }}
                    >
                      ↻ worker restarted
                    </div>
                  )}
                  <div
                    style={{
                      display: 'grid',
                      gridTemplateColumns: '14rem 1fr 6rem',
                      alignItems: 'center',
                      gap: '0.5rem',
                      fontSize: 'var(--text-xs)',
                    }}
                  >
                    <span className="mono" title={sp.name}>
                      [{sp.kind}] {sp.name}
                    </span>
                    <svg
                      width="100%"
                      height="16"
                      role="img"
                      aria-label={`${sp.name} ${formatDurationMs(sp.duration_ms)}`}
                    >
                      <rect
                        x="0"
                        y="2"
                        width="100%"
                        height="12"
                        rx="2"
                        fill="var(--surface-muted, #e5e7eb)"
                      />
                      <rect
                        x={`${leftPct}%`}
                        y="2"
                        width={`${widthPct}%`}
                        height="12"
                        rx="2"
                        fill={isErr ? '#dc2626' : '#4f46e5'}
                      />
                    </svg>
                    <span className="mono" style={{ textAlign: 'right' }}>
                      {formatDurationMs(sp.duration_ms)}
                    </span>
                  </div>
                </React.Fragment>
              );
            })}
          </div>
        )}
      </section>

      {/* LLM Calls Table */}
      <section className="card stack-md" aria-label="LLM calls">
        <h2 style={{ margin: 0, fontSize: '1.1rem' }}>
          LLM Calls ({llmCalls.length})
        </h2>
        {llmCalls.length === 0 ? (
          <p style={{ margin: 0, color: 'var(--text-muted)' }}>
            No LLM calls recorded.
          </p>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Step / Node</th>
                  <th scope="col">Model</th>
                  <th scope="col">Prompt Ver</th>
                  <th scope="col">Tokens (in / out / think)</th>
                  <th scope="col">Latency</th>
                  <th scope="col">Attempt</th>
                  <th scope="col">Error</th>
                  {isAdmin && <th scope="col">Payload</th>}
                </tr>
              </thead>
              <tbody>
                {llmCalls.map((c) => (
                  <tr key={c.id}>
                    <td className="mono">
                      #{c.step_index} {c.node} ({c.purpose})
                    </td>
                    <td className="mono">{c.model}</td>
                    <td className="mono">{c.prompt_version}</td>
                    <td className="mono">
                      {c.input_tokens} / {c.output_tokens} / {c.thinking_tokens}
                    </td>
                    <td className="mono">{formatDurationMs(c.latency_ms)}</td>
                    <td className="mono">{c.attempt}</td>
                    <td className="mono">{c.error_type ?? '—'}</td>
                    {isAdmin && (
                      <td>
                        {c.has_payload ? (
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => void handleLoadPayload(c.id)}
                          >
                            View payload
                          </button>
                        ) : (
                          <span className="mono" style={{ color: 'var(--text-muted)' }}>
                            {c.purged_at ? 'purged' : '—'}
                          </span>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {payloadError && (
          <div className="alert alert-error" role="alert">
            {payloadError}
          </div>
        )}

        {selectedPayload && (
          <div className="stack-md" style={{ marginTop: '0.5rem' }}>
            <UntrustedText
              origin="untrusted model text"
              text={selectedPayload.prompt_redacted}
              maxChars={1000}
              emptyText="(prompt purged or not stored)"
            />
            <UntrustedText
              origin="untrusted model text"
              text={selectedPayload.response_redacted}
              maxChars={1000}
              emptyText="(response purged or not stored)"
            />
          </div>
        )}
      </section>
    </div>
  );
};
