import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { ApiError, getRunEvidenceItem } from '../api/client';
import {
  CopyableHash,
  KeyValueList,
  MetricSparkline,
  Section,
  Skeleton,
  UntrustedText,
} from '../components';
import { NotFoundPage } from './ErrorPages';

const MAX_DIFF_CHARS = 2000;
const MAX_ROWS_INITIAL = 25;

function hasInstructionWarning(payload: Record<string, unknown>): boolean {
  if (payload.possible_instruction_like_text === true) return true;
  for (const key of ['notes', 'security_notes', 'warnings']) {
    const val = payload[key];
    if (Array.isArray(val) && val.includes('possible_instruction_like_text')) {
      return true;
    }
    if (typeof val === 'string' && val.includes('possible_instruction_like_text')) {
      return true;
    }
  }
  return false;
}

export const EvidenceViewerPage: React.FC = () => {
  const { runId = '', evidenceId = '' } = useParams<{
    runId: string;
    evidenceId: string;
  }>();
  const [showAllRows, setShowAllRows] = useState(false);

  const query = useQuery({
    queryKey: ['evidence-item', runId, evidenceId],
    queryFn: () => getRunEvidenceItem(runId, evidenceId),
    enabled: Boolean(runId && evidenceId),
    retry: false,
  });

  if (query.error instanceof ApiError && query.error.status === 404) {
    return <NotFoundPage />;
  }

  if (query.isLoading) {
    return (
      <div className="card">
        <Skeleton lines={5} label="Loading quarantined evidence…" />
      </div>
    );
  }

  if (query.isError || !query.data) {
    return (
      <div className="alert-banner alert-error" role="alert">
        Unable to load evidence item.
      </div>
    );
  }

  const ev = query.data;
  const payload = (ev.payload ?? {}) as Record<string, unknown>;
  const instructionFlag = hasInstructionWarning(payload);

  const renderByToolKind = () => {
    if (ev.tool === 'get_metrics') {
      const rawPoints = Array.isArray(payload.points) ? payload.points : [];
      const points = rawPoints
        .map((pt: unknown, idx) => {
          if (typeof pt === 'number') return { ts: String(idx), value: pt };
          if (pt && typeof pt === 'object' && 'value' in pt) {
            const p = pt as { timestamp?: unknown; ts?: unknown; value: unknown };
            const val = Number(p.value);
            if (!Number.isNaN(val)) {
              return {
                ts: String(p.timestamp ?? p.ts ?? idx),
                value: val,
              };
            }
          }
          return null;
        })
        .filter((p): p is { ts: string; value: number } => p !== null);

      const visiblePoints = showAllRows
        ? points
        : points.slice(0, MAX_ROWS_INITIAL);

      const statKeys = ['min', 'max', 'avg', 'latest', 'p95', 'point_count'];
      const stats = statKeys
        .filter((k) => typeof payload[k] === 'number')
        .map((k) => ({ key: k, value: String(payload[k]), mono: true }));

      return (
        <Section title="Metrics Telemetry">
          {stats.length > 0 && <KeyValueList items={stats} />}
          {points.length > 0 && (
            <MetricSparkline title={ev.source_id} points={points} />
          )}
          {visiblePoints.length > 0 && (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Timestamp</th>
                    <th scope="col">Value</th>
                  </tr>
                </thead>
                <tbody>
                  {visiblePoints.map((pt, i) => (
                    <tr key={`${pt.ts}-${i}`}>
                      <td className="mono">{pt.ts}</td>
                      <td className="mono">{pt.value}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {points.length > MAX_ROWS_INITIAL && !showAllRows && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setShowAllRows(true)}
            >
              Show all {points.length} points
            </button>
          )}
        </Section>
      );
    }

    if (ev.tool === 'search_logs') {
      const aggItems = ['total_found', 'matched_count', 'error_count', 'total_lines']
        .filter((k) => typeof payload[k] === 'number')
        .map((k) => ({ key: k, value: String(payload[k]), mono: true }));
      const rawRows = Array.isArray(payload.rows)
        ? payload.rows
        : Array.isArray(payload.lines)
          ? payload.lines
          : [];
      const visibleRows = showAllRows
        ? rawRows
        : rawRows.slice(0, MAX_ROWS_INITIAL);

      return (
        <Section title={`Log Aggregation & Sampled Rows (${rawRows.length})`}>
          {aggItems.length > 0 && <KeyValueList items={aggItems} />}
          {visibleRows.map((row: unknown, idx: number) => {
            const r =
              typeof row === 'string'
                ? { timestamp: '', level: '', msg: row }
                : ((row ?? {}) as Record<string, unknown>);
            const msg = String(r.message ?? r.msg ?? r.line ?? JSON.stringify(r));
            return (
              <div key={idx} className="card stack-sm">
                {Boolean(r.timestamp || r.level) && (
                  <div className="mono" style={{ fontSize: 'var(--text-xs)' }}>
                    {String(r.timestamp ?? '')} {String(r.level ?? '')}
                  </div>
                )}
                <UntrustedText
                  origin="quarantined tool output"
                  text={msg}
                  maxChars={400}
                />
              </div>
            );
          })}
          {rawRows.length > MAX_ROWS_INITIAL && !showAllRows && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setShowAllRows(true)}
            >
              Load remaining {rawRows.length - MAX_ROWS_INITIAL} log rows
            </button>
          )}
        </Section>
      );
    }

    if (ev.tool === 'get_trace') {
      const spans = Array.isArray(payload.spans) ? payload.spans : [];
      const visibleSpans = showAllRows
        ? spans
        : spans.slice(0, MAX_ROWS_INITIAL);
      return (
        <Section title={`Trace Spans (${spans.length})`}>
          {visibleSpans.map((sp: unknown, idx: number) => {
            const s = (sp ?? {}) as Record<string, unknown>;
            const spanId = String(s.span_id ?? s.id ?? idx);
            const dur =
              s.duration_ms !== undefined ? `${String(s.duration_ms)}ms` : '—';
            const opName = String(s.name ?? s.operation ?? 'span');
            return (
              <details key={spanId} className="card">
                <summary className="mono" style={{ cursor: 'pointer' }}>
                  span={spanId} · duration={dur} · status=
                  {String(s.status ?? 'ok')}
                </summary>
                <div className="stack-sm" style={{ marginTop: '0.5rem' }}>
                  <UntrustedText
                    origin="quarantined tool output"
                    text={`operation: ${opName}\nattributes: ${JSON.stringify(s.attributes ?? {})}`}
                    maxChars={500}
                  />
                </div>
              </details>
            );
          })}
          {spans.length > MAX_ROWS_INITIAL && !showAllRows && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setShowAllRows(true)}
            >
              Load remaining {spans.length - MAX_ROWS_INITIAL} spans
            </button>
          )}
        </Section>
      );
    }

    if (ev.tool === 'list_deploys' || ev.tool === 'get_deploy_diff') {
      const deploys = Array.isArray(payload.deploys) ? payload.deploys : [];
      const diffText =
        typeof payload.diff === 'string'
          ? payload.diff
          : typeof payload.patch === 'string'
            ? payload.patch
            : null;
      return (
        <Section title="Deployments & Diff">
          {deploys.length > 0 && (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Deploy ID</th>
                    <th scope="col">Version</th>
                    <th scope="col">Status</th>
                    <th scope="col">Timestamp</th>
                  </tr>
                </thead>
                <tbody>
                  {deploys.map((d: unknown, idx: number) => {
                    const dep = (d ?? {}) as Record<string, unknown>;
                    return (
                      <tr key={idx}>
                        <td className="mono">{String(dep.id ?? dep.deploy_id ?? idx)}</td>
                        <td className="mono">{String(dep.version ?? dep.new_version ?? '—')}</td>
                        <td className="mono">{String(dep.status ?? '—')}</td>
                        <td className="mono">{String(dep.created_at ?? dep.deployed_at ?? '—')}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          {diffText !== null && (
            <UntrustedText
              origin="quarantined tool output"
              text={diffText}
              maxChars={MAX_DIFF_CHARS}
            />
          )}
          {deploys.length === 0 && diffText === null && (
            <UntrustedText
              origin="quarantined tool output"
              text={JSON.stringify(payload, null, 2)}
              maxChars={MAX_DIFF_CHARS}
            />
          )}
        </Section>
      );
    }

    return (
      <Section title="Tool Payload">
        <UntrustedText
          origin="quarantined tool output"
          text={JSON.stringify(payload, null, 2)}
          maxChars={MAX_DIFF_CHARS}
        />
      </Section>
    );
  };

  return (
    <div className="stack-md">
      <div className="row-between">
        <Link to={`/runs/${runId}?tab=evidence`} className="btn btn-sm">
          ← Back to Run Evidence
        </Link>
        {instructionFlag && (
          <span
            className="status-badge status-escalated"
            role="status"
            data-testid="instruction-warning-chip"
          >
            <span aria-hidden="true">⚠</span>
            <span>possible_instruction_like_text</span>
          </span>
        )}
      </div>

      <Section title={`Evidence: ${ev.evidence_id}`}>
        <KeyValueList
          items={[
            { key: 'Tool', value: ev.tool, mono: true },
            { key: 'Source', value: ev.source_id, mono: true },
            {
              key: 'Window',
              value: `${ev.window_start} → ${ev.window_end}`,
              mono: true,
            },
            { key: 'Captured At', value: ev.captured_at, mono: true },
            {
              key: 'Content Hash',
              value: (
                <CopyableHash hash={ev.content_hash} label="Content Hash" />
              ),
            },
          ]}
        />
        <p
          style={{
            margin: 0,
            fontSize: 'var(--text-xs)',
            color: 'var(--text-muted)',
          }}
        >
          <strong>Evidence integrity:</strong> `content_hash` is the SHA-256
          digest computed over the canonical quarantined tool payload at
          capture time.
        </p>
      </Section>

      <UntrustedText
        origin="quarantined tool output"
        text={ev.summary}
        maxChars={500}
      />

      {renderByToolKind()}
    </div>
  );
};
