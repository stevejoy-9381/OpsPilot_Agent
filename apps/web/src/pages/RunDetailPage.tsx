import React, { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import {
  ApiError,
  cancelRun,
  getPlanReview,
  getRun,
  getRunVerification,
  listRunEvidence,
} from '../api/client';
import type {
  EvidenceResponse,
  HypothesisSummary,
  RunEventResponse,
} from '../api/types';
import { RequireRole } from '../auth/AuthContext';
import {
  Button,
  LifecycleStepper,
  ResolutionBadge,
  Skeleton,
  StatusBadge,
  UntrustedText,
} from '../components';
import { useRunEvents } from '../hooks/useRunEvents';
import { ForbiddenPage, NotFoundPage } from './ErrorPages';
import {
  ExecutionTab,
  FinalResolutionBanner,
  VerificationTab,
} from './ExecutionAndVerificationTabs';
import { RunReviewTab } from './RunReviewTab';
import { RunTraceAndCostTab } from './RunTraceAndCostTab';

type TabKey =
  | 'timeline'
  | 'evidence'
  | 'hypotheses'
  | 'review'
  | 'execution'
  | 'verification'
  | 'trace';

const TABS: { key: TabKey; label: string }[] = [
  { key: 'timeline', label: 'Timeline' },
  { key: 'evidence', label: 'Evidence' },
  { key: 'hypotheses', label: 'Hypotheses' },
  { key: 'review', label: 'Review' },
  { key: 'execution', label: 'Execution' },
  { key: 'verification', label: 'Verification' },
  { key: 'trace', label: 'Trace and cost' },
];

const TERMINAL_STATUSES = new Set(['completed', 'escalated', 'failed']);

const EVENT_META: Record<string, { icon: string; label: string }> = {
  run_created: { icon: '●', label: 'Run Created' },
  run_queued: { icon: '◷', label: 'Run Queued' },
  worker_claimed: { icon: '⚙', label: 'Worker Claimed Run' },
  run_reclaimed: { icon: '↻', label: 'Worker Lease Reclaimed' },
  worker_lease_lost: { icon: '⚠', label: 'Worker Lease Lost' },
  tool_dispatched: { icon: '⌕', label: 'Tool Dispatched' },
  observation_created: { icon: '📄', label: 'Observation Recorded' },
  gate_rejection_emitted: { icon: '⛔', label: 'Contrary-Evidence Gate Rejected' },
  plan_proposed: { icon: '📋', label: 'Recovery Plan Proposed' },
  plan_superseded: { icon: '↷', label: 'Plan Superseded' },
  approval_recorded: { icon: '✓', label: 'Human Decision Recorded' },
  approval_expired: { icon: '⏱', label: 'Approval Window Expired' },
  graph_resumed: { icon: '▶', label: 'Investigator Graph Resumed' },
  execution_claimed: { icon: '🔒', label: 'Broker Claimed Execution' },
  execution_dispatched: { icon: '⚡', label: 'Broker Dispatched Action' },
  execution_acknowledged: { icon: '✓', label: 'Broker Acknowledged Action' },
  execution_reconciled: { icon: '✓', label: 'Broker Reconciled Action' },
  execution_uncertain: { icon: '?', label: 'Broker Outcome Uncertain' },
  execution_refused: { icon: '▲', label: 'Broker Refused Execution' },
  execution_failed: { icon: '✕', label: 'Broker Execution Failed' },
  verification_completed: { icon: '🛡', label: 'Verification Completed' },
};

const SAFE_PAYLOAD_KEYS = [
  'plan_id',
  'plan_hash',
  'decision',
  'action',
  'service',
  'target_id',
  'tool',
  'evidence_id',
  'status',
  'attempts',
  'outcome',
  'verdict',
  'reason',
  'refusal_code',
  'max_calls',
  'action_execution_id',
] as const;

function renderSafeEventPayload(ev: RunEventResponse): React.ReactNode {
  const payload = ev.payload ?? {};
  const safePairs: string[] = [];
  for (const key of SAFE_PAYLOAD_KEYS) {
    const val = payload[key];
    if (
      val !== undefined &&
      val !== null &&
      (typeof val === 'string' || typeof val === 'number' || typeof val === 'boolean')
    ) {
      safePairs.push(`${key}=${String(val)}`);
    }
  }
  const freeText =
    typeof payload.message === 'string'
      ? payload.message
      : typeof payload.error === 'string'
        ? payload.error
        : null;

  return (
    <div className="stack-sm">
      {safePairs.length > 0 ? (
        <span className="mono">{safePairs.join(' · ')}</span>
      ) : (
        <span className="mono" style={{ color: 'var(--text-muted)' }}>
          —
        </span>
      )}
      {freeText && (
        <UntrustedText
          origin="system event (redacted)"
          text={freeText}
          maxChars={200}
        />
      )}
    </div>
  );
}

export const RunDetailPage: React.FC = () => {
  const { runId = '' } = useParams<{ runId: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();

  const [cancelling, setCancelling] = useState(false);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [toolFilter, setToolFilter] = useState('');

  const runQuery = useQuery({
    queryKey: ['run', runId],
    queryFn: () => getRun(runId),
    enabled: Boolean(runId),
    retry: false,
  });

  const evidenceQuery = useQuery({
    queryKey: ['run-evidence', runId],
    queryFn: () => listRunEvidence(runId),
    enabled: Boolean(runId),
    retry: false,
  });

  const planReviewQuery = useQuery({
    queryKey: ['plan-review', runQuery.data?.proposed_plan_id],
    queryFn: () => getPlanReview(runQuery.data!.proposed_plan_id!),
    enabled: Boolean(runQuery.data?.proposed_plan_id),
    retry: false,
  });

  const verificationQuery = useQuery({
    queryKey: ['run-verification', runId],
    queryFn: () => getRunVerification(runId),
    enabled: Boolean(
      runQuery.data &&
      ['verifying', 'completed', 'escalated', 'failed'].includes(
        runQuery.data.status
      )
    ),
    retry: false,
  });

  const refreshRunAndPlan = useCallback(async () => {
    await queryClient.invalidateQueries({ queryKey: ['run', runId] });
    await queryClient.invalidateQueries({ queryKey: ['run-evidence', runId] });
    await queryClient.invalidateQueries({
      queryKey: ['run-verification', runId],
    });
    const planId = runQuery.data?.proposed_plan_id;
    if (planId) {
      await queryClient.invalidateQueries({
        queryKey: ['plan-review', planId],
      });
    }
  }, [queryClient, runId, runQuery.data?.proposed_plan_id]);

  const { events, mode, retryInSeconds, reconnect } = useRunEvents(
    runId,
    runQuery.data?.status,
    () => {
      void refreshRunAndPlan();
    }
  );

  const rawTab = searchParams.get('tab');
  const normalizedParam: TabKey | null =
    rawTab === 'ledger' ? 'hypotheses' : (rawTab as TabKey | null);
  const defaultTab: TabKey =
    runQuery.data?.status === 'needs_review' ? 'review' : 'timeline';
  const activeTab: TabKey =
    normalizedParam && TABS.some((t) => t.key === normalizedParam)
      ? normalizedParam
      : defaultTab;

  if (runQuery.error instanceof ApiError && runQuery.error.status === 404) {
    return <NotFoundPage />;
  }
  if (runQuery.error instanceof ApiError && runQuery.error.status === 403) {
    return <ForbiddenPage message={runQuery.error.message} />;
  }

  if (runQuery.isLoading) {
    return (
      <div className="card">
        <Skeleton lines={5} label="Loading run details…" />
      </div>
    );
  }

  if (runQuery.isError || !runQuery.data) {
    return (
      <div className="alert-banner alert-error" role="alert">
        Failed to load run details.
      </div>
    );
  }

  const run = runQuery.data;
  const errCode =
    typeof run.last_error?.code === 'string' ? run.last_error.code : null;
  const isTerminal = TERMINAL_STATUSES.has(run.status);

  const handleCancelRun = async () => {
    setCancelling(true);
    setCancelError(null);
    try {
      await cancelRun(run.id);
      await refreshRunAndPlan();
    } catch (err) {
      setCancelError(
        err instanceof Error ? err.message : 'Unable to cancel run.'
      );
    } finally {
      setCancelling(false);
    }
  };

  const setTab = (tab: TabKey) => {
    setSearchParams({ tab }, { replace: true });
  };

  const connectionLabel =
    mode === 'live'
      ? 'Live (SSE)'
      : mode === 'polling'
        ? 'Polling (3s fallback)'
        : mode === 'reconnecting'
          ? `Reconnecting in ${retryInSeconds ?? 1}s…`
          : mode === 'offline'
            ? 'Offline — retrying…'
            : 'Stream closed (terminal status)';

  return (
    <div className="stack-md">
      <section className="card stack-sm">
        <div className="row-between">
          <div className="row-wrap">
            <Link to="/runs" className="btn btn-sm">
              ← Back to Runs
            </Link>
            <h1 style={{ margin: 0, fontSize: '1.2rem' }}>
              Run <span className="mono">{run.id.slice(0, 8)}…</span>{' '}
              <span
                className="mono"
                style={{ fontSize: '0.85rem', color: 'var(--text-muted)' }}
              >
                (v{run.version})
              </span>
            </h1>
            <StatusBadge
              status={run.status}
              resolution={run.resolution}
              errorCode={errCode}
            />
            {isTerminal && run.resolution && (
              <ResolutionBadge resolution={run.resolution} reason={errCode} />
            )}
          </div>

          <div className="row-wrap">
            <span className="mono" style={{ fontSize: '0.8rem' }}>
              Calls: {run.max_calls - run.remaining_calls}/{run.max_calls}
            </span>
            <span
              className="status-badge status-queued"
              aria-live="polite"
              data-testid="live-connection-indicator"
            >
              {connectionLabel}
            </span>
            {(mode === 'polling' || mode === 'offline') && !isTerminal && (
              <Button variant="secondary" size="sm" onClick={reconnect}>
                Reconnect SSE
              </Button>
            )}
            <RequireRole roles={['reviewer', 'admin']}>
              {!isTerminal && (
                <Button
                  variant="danger"
                  size="sm"
                  loading={cancelling}
                  onClick={() => void handleCancelRun()}
                >
                  Cancel Run
                </Button>
              )}
            </RequireRole>
          </div>
        </div>

        {/* Header Summaries: Diagnosis, Ledger, Plan, Execution, Verification */}
        <div
          className="row-wrap mono"
          style={{ fontSize: '0.8rem', color: 'var(--text-secondary)' }}
        >
          {run.diagnosis && (
            <span>
              Diagnosis: {run.diagnosis.outcome_kind} (
              {run.diagnosis.outcome_reason})
            </span>
          )}
          <span>
            Hypotheses: {run.hypotheses?.length ?? 0} (gate rejections:{' '}
            {run.gate_rejection_count ?? 0})
          </span>
          {run.proposed_plan_id && (
            <span>Plan: {run.proposed_plan_id.slice(0, 8)}…</span>
          )}
          {run.execution && <span>Execution: {run.execution.status}</span>}
          {run.verification && (
            <span>Verification: {run.verification.verdict}</span>
          )}
        </div>

        <LifecycleStepper
          status={run.status}
          resolution={run.resolution}
          errorCode={errCode}
        />

        <FinalResolutionBanner run={run} />

        {(mode === 'reconnecting' || mode === 'offline') && (
          <div className="alert-banner alert-warn" role="status">
            {mode === 'offline'
              ? 'Live updates offline. Displayed status may be stale.'
              : 'Live updates paused while reconnecting.'}
          </div>
        )}

        {cancelError && (
          <div className="alert-banner alert-error" role="alert">
            {cancelError}
          </div>
        )}

        {run.last_error && (
          <UntrustedText
            origin="system event (redacted)"
            text={JSON.stringify(run.last_error)}
            maxChars={300}
          />
        )}
      </section>

      {/* Tabs */}
      <div className="tabs" role="tablist" aria-label="Run sections">
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            id={`tab-${t.key}`}
            aria-selected={activeTab === t.key}
            aria-controls={`panel-${t.key}`}
            className="tab-btn"
            onClick={() => setTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* Tab Panels */}
      <div
        role="tabpanel"
        id={`panel-${activeTab}`}
        aria-labelledby={`tab-${activeTab}`}
      >
        {activeTab === 'review' && (
          <RunReviewTab run={run} onRefreshRun={refreshRunAndPlan} />
        )}

        {activeTab === 'timeline' && (
          <section className="card stack-sm">
            <h2 style={{ margin: 0, fontSize: '1.1rem' }}>
              Run Event Timeline ({events.length})
            </h2>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Seq</th>
                    <th scope="col">Time</th>
                    <th scope="col">Actor</th>
                    <th scope="col">Event</th>
                    <th scope="col">Details</th>
                  </tr>
                </thead>
                <tbody>
                  {events.length === 0 && (
                    <tr>
                      <td colSpan={5}>No events recorded yet.</td>
                    </tr>
                  )}
                  {events.map((ev) => {
                    const meta = EVENT_META[ev.type];
                    const icon = meta?.icon ?? '•';
                    const label = meta?.label ?? `Event: ${ev.type}`;
                    return (
                      <tr
                        key={`${ev.source ?? 'run'}:${ev.execution_id ?? ''}:${ev.seq}`}
                      >
                        <td className="mono">{ev.seq}</td>
                        <td className="mono">{ev.created_at}</td>
                        <td className="mono">{ev.actor}</td>
                        <td>
                          <span className="row-wrap">
                            <span aria-hidden="true">{icon}</span>
                            <strong>{label}</strong>
                          </span>
                        </td>
                        <td>{renderSafeEventPayload(ev)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {activeTab === 'evidence' && (
          <section className="card stack-md">
            <div className="row-between">
              <h2 style={{ margin: 0, fontSize: '1.1rem' }}>
                Quarantined Evidence ({evidenceQuery.data?.length ?? 0})
              </h2>
              <div className="row-wrap">
                <label htmlFor="evidence-tool-filter">
                  <strong>Tool:</strong>
                </label>
                <select
                  id="evidence-tool-filter"
                  className="select"
                  style={{ width: 'auto' }}
                  value={toolFilter}
                  onChange={(e) => setToolFilter(e.target.value)}
                >
                  <option value="">All tools</option>
                  <option value="get_metrics">get_metrics</option>
                  <option value="search_logs">search_logs</option>
                  <option value="get_trace">get_trace</option>
                  <option value="list_deploys">list_deploys</option>
                  <option value="get_deploy_diff">get_deploy_diff</option>
                </select>
              </div>
            </div>
            {evidenceQuery.isLoading && <Skeleton lines={3} />}
            {(() => {
              const diagIds = new Set(run.diagnosis?.evidence_ids ?? []);
              const hypIds = new Set(
                (run.hypotheses ?? []).flatMap((h) => [
                  ...(h.supporting_evidence_ids ?? []),
                  ...(h.contrary_evidence_ids ?? []),
                ])
              );
              const planIds = new Set(
                (planReviewQuery.data?.evidence ?? []).map((e) => e.evidence_id)
              );
              const filtered = (evidenceQuery.data ?? []).filter(
                (obs) => !toolFilter || obs.tool === toolFilter
              );
              if (!evidenceQuery.isLoading && filtered.length === 0) {
                return <p style={{ margin: 0 }}>No evidence items match.</p>;
              }
              return (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th scope="col">Evidence ID</th>
                        <th scope="col">Tool / Source</th>
                        <th scope="col">Window</th>
                        <th scope="col">Numeric Summary</th>
                        <th scope="col">Cited By</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filtered.map((obs: EvidenceResponse) => {
                        const p = (obs.payload ?? {}) as Record<string, unknown>;
                        const numParts = [
                          'total_found',
                          'matched_count',
                          'error_count',
                          'point_count',
                          'span_count',
                          'p95',
                          'latest',
                        ]
                          .filter((k) => typeof p[k] === 'number')
                          .map((k) => `${k}=${String(p[k])}`);
                        const citations: string[] = [];
                        if (diagIds.has(obs.evidence_id)) citations.push('Diagnosis');
                        if (hypIds.has(obs.evidence_id)) citations.push('Hypothesis');
                        if (planIds.has(obs.evidence_id)) citations.push('Plan');
                        return (
                          <tr key={obs.evidence_id}>
                            <td className="mono">
                              <Link
                                to={`/runs/${run.id}/evidence/${encodeURIComponent(obs.evidence_id)}`}
                              >
                                {obs.evidence_id}
                              </Link>
                            </td>
                            <td className="mono">
                              <div>{obs.tool}</div>
                              <div style={{ color: 'var(--text-muted)' }}>
                                {obs.source_id}
                              </div>
                            </td>
                            <td className="mono" style={{ fontSize: 'var(--text-xs)' }}>
                              {obs.window_start} → {obs.window_end}
                            </td>
                            <td className="mono">
                              {numParts.length > 0 ? numParts.join(', ') : '—'}
                            </td>
                            <td className="mono">
                              {citations.length > 0 ? citations.join(', ') : '—'}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              );
            })()}
          </section>
        )}

        {activeTab === 'hypotheses' && (
          <div className="stack-md">
            {/* Diagnosis Card */}
            <section className="card stack-sm" aria-label="Diagnosis Card">
              <div className="row-between">
                <h2 style={{ margin: 0, fontSize: '1.1rem' }}>Diagnosis</h2>
                <span className="mono" style={{ fontSize: '0.85rem' }}>
                  Gate rejections: {run.gate_rejection_count ?? 0}
                </span>
              </div>
              {!run.diagnosis ? (
                <p style={{ margin: 0 }}>No diagnosis finalized yet.</p>
              ) : (
                <>
                  {(run.diagnosis.outcome_kind === 'unknown' ||
                    run.diagnosis.outcome_kind === 'escalate') && (
                      <div className="alert-banner alert-warn" role="status">
                        <strong>
                          Outcome: {run.diagnosis.outcome_kind.toUpperCase()} —{' '}
                          {run.diagnosis.outcome_reason}
                        </strong>
                      </div>
                    )}
                  <dl className="kv-list">
                    <dt>Kind &amp; Reason</dt>
                    <dd className="mono">
                      {run.diagnosis.outcome_kind} /{' '}
                      {run.diagnosis.outcome_reason}
                    </dd>
                    <dt>Category / Mechanism / Service</dt>
                    <dd className="mono">
                      {run.diagnosis.root_cause_category} /{' '}
                      {run.diagnosis.mechanism} /{' '}
                      {run.diagnosis.root_cause_service ?? '—'}
                    </dd>
                    <dt>Confidence (Stored)</dt>
                    <dd className="mono">
                      Model label:{' '}
                      <strong>{run.diagnosis.model_confidence ?? '—'}</strong> ·
                      Capped confidence:{' '}
                      <strong>
                        {run.diagnosis.capped_confidence !== null &&
                          run.diagnosis.capped_confidence !== undefined
                          ? run.diagnosis.capped_confidence.toFixed(2)
                          : run.diagnosis.confidence.toFixed(2)}
                      </strong>
                    </dd>
                  </dl>
                  {run.diagnosis.what_would_change && (
                    <UntrustedText
                      origin="model text, not verified"
                      text={run.diagnosis.what_would_change}
                      maxChars={300}
                    />
                  )}
                </>
              )}
            </section>

            {/* Hypotheses Ledger Table */}
            <section className="card stack-md">
              <h2 style={{ margin: 0, fontSize: '1.1rem' }}>
                Hypotheses ({run.hypotheses?.length ?? 0})
              </h2>
              {(run.hypotheses ?? []).length === 0 ? (
                <p style={{ margin: 0 }}>No hypotheses recorded yet.</p>
              ) : (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th scope="col">Statement (Untrusted)</th>
                        <th scope="col">Status</th>
                        <th scope="col">Supporting Evidence</th>
                        <th scope="col">Contrary / Refuted By</th>
                        <th scope="col">Tests Run</th>
                      </tr>
                    </thead>
                    <tbody>
                      {run.hypotheses!.map((h) => (
                        <tr key={h.id}>
                          <td>
                            <div className="mono" style={{ fontSize: 'var(--text-xs)' }}>
                              {h.category} / {h.mechanism}{' '}
                              {h.service ? `(${h.service})` : ''}
                            </div>
                            <UntrustedText
                              origin="model text, not verified"
                              text={h.statement}
                              maxChars={200}
                            />
                          </td>
                          <td className="mono">
                            <strong>{h.status}</strong>
                          </td>
                          <td className="mono">
                            {(h.supporting_evidence_ids ?? []).length > 0
                              ? (h.supporting_evidence_ids ?? []).map((eid, i) => (
                                <React.Fragment key={eid}>
                                  {i > 0 && ', '}
                                  <Link
                                    to={`/runs/${run.id}/evidence/${encodeURIComponent(eid)}`}
                                  >
                                    {eid}
                                  </Link>
                                </React.Fragment>
                              ))
                              : '—'}
                          </td>
                          <td className="mono">
                            {(h.contrary_evidence_ids ?? []).length > 0
                              ? (h.contrary_evidence_ids ?? []).map((eid, i) => (
                                <React.Fragment key={eid}>
                                  {i > 0 && ', '}
                                  <Link
                                    to={`/runs/${run.id}/evidence/${encodeURIComponent(eid)}`}
                                  >
                                    {eid}
                                  </Link>
                                </React.Fragment>
                              ))
                              : '—'}
                          </td>
                          <td className="mono">
                            {((h as HypothesisSummary).tests_run ?? []).join(', ') || '—'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
        )}

        {activeTab === 'execution' && (
          <ExecutionTab execution={run.execution} />
        )}

        {activeTab === 'verification' && (
          <VerificationTab
            run={run}
            verification={verificationQuery.data ?? run.verification}
          />
        )}

        {activeTab === 'trace' && <RunTraceAndCostTab runId={run.id} />}
      </div>
    </div>
  );
};
