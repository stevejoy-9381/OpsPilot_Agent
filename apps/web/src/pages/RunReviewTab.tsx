import React, { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  getPlanDecision,
  getPlanReview,
  submitPlanDecision,
} from '../api/client';
import { DecisionErrorGuidance, mapDecisionError } from '../api/errors';
import type { PlanReviewResponse, RunWithVerification } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import {
  Button,
  CopyableHash,
  Countdown,
  DecisionConfirmDialog,
  KeyValueList,
  ResolutionBadge,
  Skeleton,
  UntrustedText,
} from '../components';
import { LabOnlyNotice } from './ExecutionAndVerificationTabs';

interface RunReviewTabProps {
  run: RunWithVerification;
  onRefreshRun: () => Promise<void>;
}

/**
 * Fixed template plain-language summary using ONLY structured fields.
 * Never includes model prose (model_note / what_would_change).
 */
export function buildFixedPlanSummary(review: PlanReviewResponse): string {
  const svc = review.service ?? 'target service';
  if (review.action === 'rollback_service') {
    return `Roll back ${svc} from ${review.current_version ?? 'unknown'} to ${review.target_version ?? 'previous version'}. This changes the lab service only.`;
  }
  if (review.action === 'restart_service') {
    return `Restart ${svc} (version ${review.current_version ?? 'unknown'} unchanged). This resets in-process client state on the lab service only.`;
  }
  return `Execute ${review.action} on ${svc}. This changes the lab service only.`;
}

function createIdempotencyKey(): string {
  if (
    typeof crypto !== 'undefined' &&
    typeof crypto.randomUUID === 'function'
  ) {
    return crypto.randomUUID();
  }
  return `idem-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export const RunReviewTab: React.FC<RunReviewTabProps> = ({
  run,
  onRefreshRun,
}) => {
  const { canDecide } = useAuth();
  const queryClient = useQueryClient();
  const planId = run.proposed_plan_id ?? null;

  const [nowMs, setNowMs] = useState(() => Date.now());
  const [reason, setReason] = useState('');
  const [validationMsg, setValidationMsg] = useState<string | null>(null);

  const [pendingDecision, setPendingDecision] = useState<
    'approve' | 'reject' | null
  >(null);
  const [attemptDecision, setAttemptDecision] = useState<'approve' | 'reject'>(
    'approve'
  );
  const [attemptKey, setAttemptKey] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorGuidance, setErrorGuidance] =
    useState<DecisionErrorGuidance | null>(null);
  const [decisionSuccess, setDecisionSuccess] = useState<string | null>(null);

  // Staleness snapshot: recorded at initial load of this plan
  const snapshotRef = useRef<{
    planId: string;
    runVersion: number;
    planHash: string;
    frozenReview: PlanReviewResponse;
  } | null>(null);
  const [isStale, setIsStale] = useState(false);

  const approveBtnRef = useRef<HTMLButtonElement>(null);
  const rejectBtnRef = useRef<HTMLButtonElement>(null);

  const reviewQuery = useQuery({
    queryKey: ['plan-review', planId],
    queryFn: () => getPlanReview(planId!),
    enabled: Boolean(planId),
    retry: false,
  });

  useEffect(() => {
    if (!planId || !reviewQuery.data) return;
    if (!snapshotRef.current || snapshotRef.current.planId !== planId) {
      snapshotRef.current = {
        planId,
        runVersion: run.version,
        planHash: reviewQuery.data.plan_hash,
        frozenReview: reviewQuery.data,
      };
      setIsStale(false);
      return;
    }
    if (
      snapshotRef.current.runVersion !== run.version ||
      snapshotRef.current.planHash !== reviewQuery.data.plan_hash
    ) {
      setIsStale(true);
    }
  }, [planId, run.version, reviewQuery.data]);

  const shouldFetchDecision =
    Boolean(planId) &&
    reviewQuery.data !== undefined &&
    (run.status !== 'needs_review' || reviewQuery.data.status !== 'proposed');

  const decisionReadQuery = useQuery({
    queryKey: ['plan-decision', planId],
    queryFn: () => getPlanDecision(planId!),
    enabled: shouldFetchDecision,
    retry: false,
  });

  const activeReview =
    isStale && snapshotRef.current
      ? snapshotRef.current.frozenReview
      : reviewQuery.data;

  const expiresAtMs = activeReview
    ? Date.parse(activeReview.expires_at)
    : Number.POSITIVE_INFINITY;

  useEffect(() => {
    if (!activeReview) return;
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [activeReview]);

  // No-plan variants (false_alarm_closed, escalated, or still investigating)
  if (!planId) {
    if (run.resolution === 'false_alarm_closed') {
      const evIds = run.diagnosis?.evidence_ids ?? run.evidence_ids ?? [];
      return (
        <section className="card stack-md" aria-label="False Alarm Closure">
          <div className="row-between">
            <h2 style={{ margin: 0, fontSize: '1.15rem' }}>
              No Action Plan — Closed Automatically
            </h2>
            <ResolutionBadge resolution="false_alarm_closed" />
          </div>
          <p style={{ margin: 0 }}>
            This run was <strong>closed automatically</strong> as a false alarm
            (reason:{' '}
            <code className="mono">
              {run.diagnosis?.outcome_reason ?? 'false_alarm_no_action'}
            </code>
            ). No remediation plan was created.
          </p>
          <div>
            <strong>Baseline-return evidence:</strong>{' '}
            {evIds.length > 0
              ? evIds.map((eid, i) => (
                <React.Fragment key={eid}>
                  {i > 0 && ', '}
                  <Link
                    to={`/runs/${run.id}/evidence/${encodeURIComponent(eid)}`}
                    className="mono"
                  >
                    {eid}
                  </Link>
                </React.Fragment>
              ))
              : '(none)'}
          </div>
        </section>
      );
    }

    if (run.status === 'escalated' || run.status === 'failed') {
      const reasonCode =
        (typeof run.last_error?.code === 'string' && run.last_error.code) ||
        run.diagnosis?.outcome_reason ||
        run.status;
      const evIds = run.diagnosis?.evidence_ids ?? run.evidence_ids ?? [];
      return (
        <section className="card stack-md" aria-label="Escalated Without Plan">
          <h2 style={{ margin: 0, fontSize: '1.15rem' }}>
            No Action Plan Proposed ({run.status})
          </h2>
          <div className="alert-banner alert-warn" role="status">
            Run transitioned to <strong>{run.status}</strong> (reason:{' '}
            <code className="mono">{reasonCode}</code>) without generating an
            action plan.
          </div>
          <div>
            <strong>Captured evidence:</strong>{' '}
            {evIds.length > 0
              ? evIds.map((eid, i) => (
                <React.Fragment key={eid}>
                  {i > 0 && ', '}
                  <Link
                    to={`/runs/${run.id}/evidence/${encodeURIComponent(eid)}`}
                    className="mono"
                  >
                    {eid}
                  </Link>
                </React.Fragment>
              ))
              : '(none)'}
          </div>
        </section>
      );
    }

    return (
      <section className="card">
        <h2 style={{ marginTop: 0 }}>Plan Review</h2>
        <p style={{ margin: 0 }}>
          No action plan has been proposed for this run yet.
        </p>
      </section>
    );
  }

  if (reviewQuery.isLoading || !activeReview) {
    return (
      <div className="card">
        <Skeleton lines={6} label="Loading plan review facts…" />
      </div>
    );
  }

  if (reviewQuery.isError) {
    return (
      <div className="alert-banner alert-error" role="alert">
        Unable to load plan review payload.
      </div>
    );
  }

  const review = activeReview;
  const isExpiredLocally = nowMs >= expiresAtMs;
  const isRunInReview = run.status === 'needs_review';
  const isPlanProposed = review.status === 'proposed';

  let disabledReason: string | null = null;
  if (isStale) {
    disabledReason = 'This plan changed since you opened it. Reload to review.';
  } else if (!isRunInReview) {
    disabledReason = `Run is in '${run.status}' (must be 'needs_review').`;
  } else if (!isPlanProposed) {
    disabledReason = `Plan is '${review.status}' (must be 'proposed').`;
  } else if (isExpiredLocally) {
    disabledReason = 'Expired (the server decides)';
  }

  const controlsEnabled =
    canDecide &&
    !isStale &&
    isRunInReview &&
    isPlanProposed &&
    !isExpiredLocally &&
    !isSubmitting;

  const handleAcknowledgeStale = () => {
    if (reviewQuery.data && planId) {
      snapshotRef.current = {
        planId,
        runVersion: run.version,
        planHash: reviewQuery.data.plan_hash,
        frozenReview: reviewQuery.data,
      };
    }
    setIsStale(false);
    setErrorGuidance(null);
  };

  const restoreTriggerFocus = (kind: 'approve' | 'reject' | null) => {
    window.setTimeout(() => {
      if (kind === 'approve') approveBtnRef.current?.focus();
      if (kind === 'reject') rejectBtnRef.current?.focus();
    }, 0);
  };

  const openConfirm = (kind: 'approve' | 'reject') => {
    setValidationMsg(null);
    setErrorGuidance(null);
    if (kind === 'reject' && !reason.trim()) {
      setValidationMsg('A plain-text reason is required to reject a plan.');
      return;
    }
    setAttemptDecision(kind);
    setAttemptKey(createIdempotencyKey());
    setPendingDecision(kind);
  };

  const executeDecision = async (
    kind: 'approve' | 'reject',
    idempotencyKey: string
  ) => {
    setIsSubmitting(true);
    setErrorGuidance(null);
    setDecisionSuccess(null);
    try {
      const res = await submitPlanDecision(
        review.plan_id,
        {
          decision: kind,
          submitted_plan_hash: review.plan_hash,
          reason: reason.trim(),
        },
        {
          ifMatch: run.version,
          idempotencyKey,
        }
      );
      setPendingDecision(null);
      setAttemptKey(null);
      setDecisionSuccess(
        res.decision === 'approve'
          ? `Approved. Waiting for the broker to execute (plan: ${res.plan_status}, run: ${res.run_status}, version: ${res.run_version}).`
          : `Rejected — run transitioned to ${res.run_status} (reviewer_rejected, version: ${res.run_version}).`
      );
      snapshotRef.current = null;
      await onRefreshRun();
      await queryClient.invalidateQueries({ queryKey: ['plan-review', planId] });
      await queryClient.invalidateQueries({
        queryKey: ['plan-decision', planId],
      });
    } catch (err) {
      const guidance = mapDecisionError(err);

      // Network failure with unknown outcome: check GET /plans/{id}/decision first
      if (guidance.code === 'network_error') {
        try {
          const existing = await getPlanDecision(review.plan_id);
          setPendingDecision(null);
          setAttemptKey(null);
          setErrorGuidance(null);
          setDecisionSuccess(
            existing.decision === 'approve'
              ? `Approved. Waiting for the broker to execute (confirmed from server, version: ${existing.run_version}).`
              : `Rejected — run transitioned to ${existing.run_status} (reviewer_rejected, confirmed from server).`
          );
          snapshotRef.current = null;
          await onRefreshRun();
          await queryClient.invalidateQueries({
            queryKey: ['plan-review', planId],
          });
          await queryClient.invalidateQueries({
            queryKey: ['plan-decision', planId],
          });
          return;
        } catch {
          // Decision not recorded (or unreachable): offer Retry Same Attempt with SAME Idempotency-Key
        }
      }

      setErrorGuidance(guidance);
      setPendingDecision(null);
      if (!guidance.retrySameAttempt) {
        setAttemptKey(null);
      }
      if (guidance.reloadPlan) {
        snapshotRef.current = null;
        await onRefreshRun();
        await queryClient.invalidateQueries({
          queryKey: ['plan-review', planId],
        });
        await queryClient.invalidateQueries({
          queryKey: ['plan-decision', planId],
        });
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="stack-md">
      {/* Staleness Banner */}
      {isStale && (
        <div
          className="alert-banner alert-warn row-between"
          role="alert"
          data-testid="plan-stale-banner"
        >
          <span>
            <strong>This plan changed since you opened it.</strong> Decision
            controls are disabled until you reload the new data.
          </span>
          <Button
            variant="primary"
            size="sm"
            onClick={handleAcknowledgeStale}
          >
            Reload New Plan
          </Button>
        </div>
      )}

      {/* Fixed-Template Plain-Language Headline (never model prose) */}
      <LabOnlyNotice />
      <section className="alert-banner alert-info" aria-label="Plan Summary">
        <strong data-testid="fixed-plan-summary">
          {buildFixedPlanSummary(review)}
        </strong>
      </section>

      {decisionSuccess && (
        <div
          className="alert-banner alert-info row-between"
          role="status"
          aria-live="polite"
        >
          <span>{decisionSuccess}</span>
          <Link to={`/runs/${run.id}?tab=execution`} className="btn btn-sm">
            View Execution &amp; Verification →
          </Link>
        </div>
      )}

      {errorGuidance && (
        <div className="alert-banner alert-error stack-sm" role="alert">
          <div>
            <strong>{errorGuidance.code}:</strong> {errorGuidance.message}
          </div>
          <div style={{ fontSize: '0.85rem' }}>
            Next step: {errorGuidance.nextAction}
          </div>
          {errorGuidance.retrySameAttempt && attemptKey && (
            <div>
              <Button
                variant="primary"
                size="sm"
                disabled={isSubmitting}
                onClick={() =>
                  void executeDecision(attemptDecision, attemptKey)
                }
              >
                Retry Same Attempt
              </Button>
            </div>
          )}
        </div>
      )}

      {/* (a) Action Card */}
      <section className="card stack-sm" aria-label="Proposed Action">
        <h2 style={{ margin: 0, fontSize: '1.05rem' }}>
          (a) Proposed Action (Verified Facts)
        </h2>
        <KeyValueList
          items={[
            { key: 'Action', value: review.action, mono: true },
            { key: 'Target ID', value: review.target_id ?? '—', mono: true },
            { key: 'Service', value: review.service ?? '—', mono: true },
            {
              key: 'Version Transition',
              value: `${review.current_version ?? '—'} → ${review.target_version ?? '(unchanged)'}`,
              mono: true,
            },
            {
              key: 'Rollback Route',
              value: review.rollback_route ?? '—',
            },
          ]}
        />
      </section>

      {/* (b) Diagnosis Summary & Cited Evidence */}
      <section className="card stack-sm" aria-label="Diagnosis & Cited Evidence">
        <h2 style={{ margin: 0, fontSize: '1.05rem' }}>
          (b) Diagnosis &amp; Cited Evidence
        </h2>
        {review.diagnosis ? (
          <KeyValueList
            items={[
              {
                key: 'Category / Mechanism',
                value: `${review.diagnosis.category} / ${review.diagnosis.mechanism}`,
                mono: true,
              },
              {
                key: 'Service',
                value:
                  (review.diagnosis.service ?? '—') +
                  (review.diagnosis.culprit_deploy_id
                    ? ` (deploy: ${review.diagnosis.culprit_deploy_id})`
                    : ''),
                mono: true,
              },
              {
                key: 'Confidence',
                value: `${review.diagnosis.capped_confidence !== null && review.diagnosis.capped_confidence !== undefined ? review.diagnosis.capped_confidence.toFixed(2) : '—'} (model label: ${review.diagnosis.model_label ?? '—'})`,
              },
              {
                key: 'Outcome',
                value: `${review.diagnosis.outcome_kind} / ${review.diagnosis.outcome_reason}`,
                mono: true,
              },
            ]}
          />
        ) : (
          <p style={{ margin: 0 }}>No diagnosis summary attached.</p>
        )}

        <h3 style={{ margin: '0.5rem 0 0', fontSize: '0.95rem' }}>
          Cited Evidence ({review.evidence?.length ?? 0})
        </h3>
        {(review.evidence ?? []).length === 0 ? (
          <p style={{ margin: 0 }}>No evidence items linked.</p>
        ) : (
          <ul style={{ margin: 0, paddingLeft: '1.1rem' }} className="stack-sm">
            {review.evidence!.map((item) => (
              <li key={item.evidence_id}>
                <div className="row-between">
                  <span className="mono">
                    <strong>{item.evidence_id}</strong> ({item.tool} —{' '}
                    {item.source})
                  </span>
                  <Link
                    to={`/runs/${run.id}/evidence/${encodeURIComponent(item.evidence_id)}`}
                    className="btn btn-sm"
                  >
                    Open in Viewer
                  </Link>
                </div>
                <div
                  className="mono"
                  style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}
                >
                  {item.window_start} → {item.window_end}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* (c) Rivals Considered & Refuted */}
      <section className="card stack-sm" aria-label="Rivals Considered">
        <h2 style={{ margin: 0, fontSize: '1.05rem' }}>
          (c) Rivals Considered &amp; Refuted (
          {review.ledger_summary?.rivals_considered?.length ?? 0})
        </h2>
        {(review.ledger_summary?.rivals_considered ?? []).length === 0 ? (
          <p style={{ margin: 0 }}>No rival hypotheses recorded.</p>
        ) : (
          <ul style={{ margin: 0, paddingLeft: '1.1rem' }} className="stack-sm">
            {review.ledger_summary!.rivals_considered!.map((rival) => (
              <li key={rival.hypothesis_id}>
                <div className="mono">
                  <strong>{rival.hypothesis_id}</strong> [{rival.status}]:{' '}
                  {rival.category} / {rival.mechanism}{' '}
                  {rival.service ? `(${rival.service})` : ''}
                </div>
                <div style={{ fontSize: '0.82rem' }}>
                  Refuted by:{' '}
                  {(rival.refuting_evidence_ids ?? []).length > 0
                    ? rival.refuting_evidence_ids!.map((eid, idx) => (
                      <React.Fragment key={eid}>
                        {idx > 0 && ', '}
                        <Link
                          to={`/runs/${run.id}/evidence/${encodeURIComponent(eid)}`}
                          className="mono"
                        >
                          {eid}
                        </Link>
                      </React.Fragment>
                    ))
                    : '(none)'}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* (d) Policy Checks P1-P10 */}
      <section className="card stack-sm" aria-label="Policy Checks">
        <h2 style={{ margin: 0, fontSize: '1.05rem' }}>
          (d) Policy Checks P1–P10 (policy_version:{' '}
          <span className="mono">
            {review.policy_results?.policy_version ?? 'v1'}
          </span>
          )
        </h2>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Rule</th>
                <th scope="col">Code</th>
                <th scope="col">Result</th>
                <th scope="col">Inputs</th>
              </tr>
            </thead>
            <tbody>
              {(review.policy_results?.checks_passed ?? []).map((chk) => (
                <tr key={chk.rule_id}>
                  <td className="mono">{chk.rule_id}</td>
                  <td className="mono">{chk.code}</td>
                  <td>
                    <span
                      className={`status-badge ${chk.passed ? 'status-completed' : 'status-failed'}`}
                    >
                      <span aria-hidden="true">{chk.passed ? '✓' : '✕'}</span>
                      <span>{chk.passed ? 'PASS' : 'FAIL'}</span>
                    </span>
                  </td>
                  <td className="mono" style={{ fontSize: 'var(--text-xs)' }}>
                    {JSON.stringify(chk.inputs ?? {})}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* (e) Plan Hash & Expiry */}
      <section className="card stack-sm" aria-label="Plan Hash and Expiry">
        <h2 style={{ margin: 0, fontSize: '1.05rem' }}>
          (e) Plan Hash &amp; Expiry
        </h2>
        <KeyValueList
          items={[
            {
              key: 'Plan Hash',
              value: <CopyableHash hash={review.plan_hash} label="Plan Hash" />,
            },
            {
              key: 'Absolute Expiry (UTC)',
              value: review.expires_at,
              mono: true,
            },
            {
              key: 'Countdown (display only)',
              value: (
                <span className="row-wrap" data-testid="plan-countdown">
                  <Countdown expiresAt={review.expires_at} />
                  {isExpiredLocally && (
                    <span className="status-badge status-failed">
                      Expired (the server decides)
                    </span>
                  )}
                </span>
              ),
            },
          ]}
        />
      </section>

      {/* (f) Untrusted Model Text Callouts */}
      <section className="stack-sm" aria-label="Untrusted Model Notes">
        <h2 style={{ margin: 0, fontSize: '1.05rem' }}>
          (f) Untrusted Model Text
        </h2>
        <UntrustedText
          origin="untrusted model text"
          text={review.model_note?.text}
          maxChars={300}
          emptyText="(no model note)"
        />
        <UntrustedText
          origin="untrusted model text"
          text={review.what_would_change?.text}
          maxChars={200}
          emptyText="(no falsification note)"
        />
      </section>

      {/* Recorded Decision (read-only when run not in needs_review or plan not proposed) */}
      {decisionReadQuery.data && (
        <section className="card stack-sm" aria-label="Recorded Decision">
          <h2 style={{ margin: 0, fontSize: '1.05rem' }}>
            Recorded Decision (Read-Only)
          </h2>
          <KeyValueList
            items={[
              {
                key: 'Decision',
                value: decisionReadQuery.data.decision,
                mono: true,
              },
              {
                key: 'Reviewer',
                value: decisionReadQuery.data.reviewer_id,
                mono: true,
              },
              {
                key: 'Decided At',
                value: decisionReadQuery.data.decided_at,
                mono: true,
              },
            ]}
          />
          {decisionReadQuery.data.reason && (
            <UntrustedText
              origin="operator input"
              text={decisionReadQuery.data.reason}
              maxChars={250}
            />
          )}
        </section>
      )}

      {/* Decision Controls: NEVER rendered for viewer */}
      {canDecide && (
        <section
          className="card stack-md"
          aria-label="Reviewer Decision Controls"
        >
          <h3 style={{ margin: 0, fontSize: '1rem' }}>Reviewer Decision</h3>

          {disabledReason && (
            <div className="alert-banner alert-warn" role="status">
              Decision controls disabled: {disabledReason}
            </div>
          )}

          {validationMsg && (
            <div className="alert-banner alert-error" role="alert">
              {validationMsg}
            </div>
          )}

          <div className="stack-sm">
            <label htmlFor="decision-reason">
              <strong>
                Reason (optional for Approve; required for Reject, max 500 chars)
              </strong>
            </label>
            <textarea
              id="decision-reason"
              className="textarea"
              rows={3}
              maxLength={500}
              disabled={!controlsEnabled}
              value={reason}
              onChange={(e) => {
                setReason(e.target.value);
                if (validationMsg) setValidationMsg(null);
              }}
            />
          </div>

          <div className="row-wrap">
            <button
              ref={approveBtnRef}
              type="button"
              className="btn btn-primary"
              disabled={!controlsEnabled}
              onClick={() => openConfirm('approve')}
            >
              Approve Plan
            </button>
            <button
              ref={rejectBtnRef}
              type="button"
              className="btn btn-danger"
              disabled={!controlsEnabled}
              onClick={() => openConfirm('reject')}
            >
              Reject &amp; Escalate
            </button>
          </div>
        </section>
      )}

      <DecisionConfirmDialog
        isOpen={pendingDecision !== null}
        decision={pendingDecision ?? 'approve'}
        action={review.action}
        service={review.service}
        targetId={review.target_id}
        currentVersion={review.current_version}
        targetVersion={review.target_version}
        planHash={review.plan_hash}
        expiresAt={review.expires_at}
        reason={reason}
        isSubmitting={isSubmitting}
        onConfirm={() => {
          if (pendingDecision && attemptKey) {
            void executeDecision(pendingDecision, attemptKey);
          }
        }}
        onCancel={() => {
          const prev = pendingDecision;
          setPendingDecision(null);
          setAttemptKey(null);
          restoreTriggerFocus(prev);
        }}
      />
    </div>
  );
};
