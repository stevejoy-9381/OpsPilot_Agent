import React from 'react';
import type {
  ExecutionSummary,
  RunWithVerification,
  VerificationResultView,
  VerificationSample,
} from '../api/types';
import { KeyValueList, Section, UntrustedText } from '../components';

const EXECUTION_STATUS_META: Record<string, { icon: string; label: string }> = {
  queued: { icon: '◷', label: 'Queued for Broker' },
  claimed: { icon: '🔒', label: 'Claimed by Broker' },
  dispatched: { icon: '⚡', label: 'Dispatched to Target' },
  acknowledged: { icon: '✓', label: 'Acknowledged by Target' },
  uncertain: { icon: '?', label: 'Uncertain Outcome' },
  reconciled: { icon: '✓', label: 'Reconciled with Target' },
  failed: { icon: '✕', label: 'Execution Failed' },
  refused: { icon: '▲', label: 'Refused by Pre-Dispatch Check' },
};

const REFUSAL_MEANINGS: Record<string, string> = {
  execution_or_plan_missing: 'Referenced execution or action plan row is missing.',
  plan_not_approved: 'Action plan is not in approved status.',
  approval_invalid_or_missing: 'No valid human reviewer approval record exists.',
  plan_hash_integrity_failed: 'Stored plan hash failed cryptographic integrity verification.',
  execution_expired: 'Approved plan expired before broker dispatch (B5).',
  action_key_mismatch: 'Execution action_key does not match plan hash.',
  target_or_action_not_allowed: 'Target or action is outside the static allowlist.',
  stale_target: 'Live target version changed since investigation (B8).',
  target_unavailable: 'Target admin state endpoint was unreachable.',
  target_locked: 'Another execution already holds the per-target lock (B9).',
  run_not_approved_or_stale: 'Run status or version changed before dispatch (B10).',
};

export const LabOnlyNotice: React.FC = () => (
  <div
    className="alert-banner alert-info"
    role="note"
    data-testid="lab-only-notice"
    style={{ fontSize: 'var(--text-xs)' }}
  >
    <strong>Synthetic Local Lab Only:</strong> All actions, target mutations,
    and recovery verifications apply strictly to the local Docker Compose lab
    environment.
  </div>
);

export const FinalResolutionBanner: React.FC<{ run: RunWithVerification }> = ({
  run,
}) => {
  const errCode =
    typeof run.last_error?.code === 'string' ? run.last_error.code : null;

  if (run.status === 'completed' && run.resolution === 'false_alarm_closed') {
    return (
      <div
        className="alert-banner alert-info"
        role="status"
        data-testid="final-resolution-banner"
      >
        <strong>ⓘ✓ Closed automatically as a false alarm</strong> — evidence
        shown; reopen is not available in this version.
      </div>
    );
  }

  if (run.status === 'completed' && run.resolution === 'verified_recovery') {
    return (
      <div
        className="alert-banner"
        style={{
          background: 'var(--st-completed-bg)',
          color: 'var(--st-completed-fg)',
          borderColor: 'var(--st-completed-fg)',
        }}
        role="status"
        data-testid="final-resolution-banner"
      >
        <strong>✓✓ Verified Recovery</strong> — Service health, workload load,
        and independent synthetic probes passed post-action verification.
      </div>
    );
  }

  if (run.status === 'escalated') {
    return (
      <div
        className="alert-banner alert-warn"
        role="status"
        data-testid="final-resolution-banner"
      >
        <strong>▲ Escalated ({errCode ?? run.resolution ?? 'escalated'})</strong>{' '}
        — Automated recovery halted; human operator review is required.
      </div>
    );
  }

  if (run.status === 'failed') {
    return (
      <div
        className="alert-banner alert-error"
        role="alert"
        data-testid="final-resolution-banner"
      >
        <strong>✕ Failed ({errCode ?? 'failed'})</strong> — Run terminated with
        an unrecoverable failure.
      </div>
    );
  }

  return null;
};

export const ExecutionTab: React.FC<{
  execution: ExecutionSummary | null | undefined;
}> = ({ execution }) => {
  if (!execution) {
    return (
      <Section title="Broker Execution">
        <LabOnlyNotice />
        <p style={{ margin: 0 }}>
          No broker execution has been queued for this run.
        </p>
      </Section>
    );
  }

  const meta = EXECUTION_STATUS_META[execution.status] ?? {
    icon: '•',
    label: execution.status,
  };
  const showUncertainNote =
    execution.status === 'uncertain' || execution.status === 'reconciled';

  return (
    <div className="stack-md">
      <LabOnlyNotice />
      <Section title="Broker Execution">
        <div className="row-wrap">
          <span
            className={`status-badge ${
              execution.status === 'acknowledged' ||
              execution.status === 'reconciled'
                ? 'status-completed'
                : execution.status === 'failed'
                  ? 'status-failed'
                  : execution.status === 'refused' ||
                      execution.status === 'uncertain'
                    ? 'status-escalated'
                    : 'status-executing'
            }`}
            aria-label={`Execution status: ${meta.label}`}
          >
            <span aria-hidden="true">{meta.icon}</span>
            <span>
              {execution.status} — {meta.label}
            </span>
          </span>
        </div>

        {showUncertainNote && (
          <div className="alert-banner alert-warn" role="status">
            The outcome was unclear; the system checked the real target state
            before doing anything else.
          </div>
        )}

        {execution.refusal_code && (
          <div className="alert-banner alert-error" role="status">
            <strong>Refusal Code: {execution.refusal_code}</strong> —{' '}
            {REFUSAL_MEANINGS[execution.refusal_code] ??
              'Pre-dispatch check refused execution.'}
          </div>
        )}

        <KeyValueList
          items={[
            { key: 'Execution ID', value: execution.id, mono: true },
            { key: 'Attempts', value: String(execution.attempts ?? 0), mono: true },
            { key: 'Target', value: execution.target_id ?? '—', mono: true },
            {
              key: 'Target Version Before → After',
              value: `${execution.target_before_version ?? '—'} → ${execution.target_after_version ?? '—'}`,
              mono: true,
            },
            {
              key: 'Dispatched At',
              value: execution.dispatched_at ?? '—',
              mono: true,
            },
            {
              key: 'Completed At',
              value: execution.completed_at ?? '—',
              mono: true,
            },
          ]}
        />

        <h3 style={{ margin: '0.5rem 0 0', fontSize: '0.95rem' }}>
          Ordered Audit Trail (B1–B10 &amp; Dispatch Events)
        </h3>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Time</th>
                <th scope="col">Actor</th>
                <th scope="col">Event</th>
                <th scope="col">Checks / Inputs</th>
              </tr>
            </thead>
            <tbody>
              {(execution.audit_trail ?? []).map((entry, idx) => (
                <tr key={`${entry.time}-${idx}`}>
                  <td className="mono">{entry.time}</td>
                  <td className="mono">{entry.who}</td>
                  <td className="mono">
                    <strong>{entry.what}</strong>
                  </td>
                  <td>
                    <UntrustedText
                      origin="system event (redacted)"
                      text={JSON.stringify(entry.evidence)}
                      maxChars={300}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Section>
    </div>
  );
};

function getVerdictBanner(
  v: VerificationResultView,
  runResolution?: string | null
): { className: string; style?: React.CSSProperties; text: string } {
  const isVerifiedGreen =
    v.verdict === 'recovered' && runResolution === 'verified_recovery';

  if (isVerifiedGreen) {
    return {
      className: 'alert-banner',
      style: {
        background: 'var(--st-completed-bg)',
        color: 'var(--st-completed-fg)',
        borderColor: 'var(--st-completed-fg)',
      },
      text: `✓✓ Verdict: RECOVERED (${v.reason}) — All target-state, health-limit, load-comparability, and synthetic probe checks passed for consecutive intervals.`,
    };
  }

  if (v.verdict === 'inconclusive') {
    const missingMap: Record<string, string> = {
      metrics_missing: 'Prometheus returned empty or missing metric series.',
      metrics_stale: 'Latest Prometheus scrape lagged or exhibited clock skew.',
      insufficient_samples:
        'Too few workload requests or intervals completed before the deadline.',
      load_not_comparable:
        'Post-action workload RPS fell outside the comparable [0.5x, 2.0x] baseline band.',
      probe_metrics_disagree:
        'Synthetic probe result disagreed with Prometheus workload metrics.',
      deadline_exceeded:
        'Verification deadline elapsed before required consecutive healthy intervals completed.',
      verifier_error: 'Internal verifier error prevented a deterministic verdict.',
    };
    const detail =
      missingMap[v.reason] ?? 'Required verification evidence was incomplete.';
    return {
      className: 'alert-banner alert-warn',
      text: `▲ Verdict: INCONCLUSIVE (${v.reason}) — ${detail} This run was escalated to a human operator.`,
    };
  }

  return {
    className: 'alert-banner alert-error',
    text: `✕ Verdict: NOT RECOVERED (${v.reason}) — Target remained unhealthy or relapsed after execution. Escalated to a human operator.`,
  };
}

function classifyInterval(sample: VerificationSample): {
  icon: string;
  label: string;
  cls: string;
} {
  if (sample.interval_healthy) {
    return { icon: '✓', label: 'Healthy', cls: 'status-completed' };
  }
  if (
    sample.failure_reason === 'load_not_comparable' ||
    sample.failure_reason === 'insufficient_samples'
  ) {
    return { icon: '▲', label: 'Not Comparable', cls: 'status-escalated' };
  }
  return { icon: '✕', label: 'Unhealthy', cls: 'status-failed' };
}

export const VerificationTab: React.FC<{
  run: RunWithVerification;
  verification: VerificationResultView | null | undefined;
}> = ({ run, verification }) => {
  const isVerifying = run.status === 'verifying';

  if (!verification && !isVerifying) {
    return (
      <Section title="Independent Recovery Verification">
        <LabOnlyNotice />
        <p style={{ margin: 0 }}>
          Verification data not yet available for this run.
        </p>
      </Section>
    );
  }

  const samples = verification?.samples ?? [];
  const requiredConsecutive = verification?.required_consecutive ?? 2;
  const settleSeconds = verification?.settle_seconds ?? 10;
  const intervalSeconds = verification?.interval_seconds ?? 15;
  const healthyCount = samples.filter((s) => s.interval_healthy).length;

  const estRemainingSec = verification?.deadline_at
    ? Math.max(
        0,
        Math.round((Date.parse(verification.deadline_at) - Date.now()) / 1000)
      )
    : Math.max(
        0,
        settleSeconds + (requiredConsecutive - healthyCount) * intervalSeconds
      );

  const banner = verification
    ? getVerdictBanner(verification, run.resolution)
    : null;

  const fmtPct = (v?: number) =>
    v !== undefined ? `${(v * 100).toFixed(2)}%` : '—';
  const fmtMs = (v?: number) => (v !== undefined ? `${v.toFixed(1)} ms` : '—');

  return (
    <div className="stack-md">
      <LabOnlyNotice />
      <Section title="Independent Recovery Verification">
        {isVerifying && (
          <div className="alert-banner alert-info" role="status">
            <strong>Verifying in progress:</strong> {settleSeconds}s settle
            window + {requiredConsecutive} × {intervalSeconds}s consecutive
            healthy intervals required (estimated remaining: ~{estRemainingSec}
            s).
          </div>
        )}

        {banner && !isVerifying && (
          <div
            className={banner.className}
            style={banner.style}
            role="status"
            data-testid="verification-verdict-banner"
          >
            {banner.text}
          </div>
        )}

        {verification && (
          <>
            <KeyValueList
              items={[
                {
                  key: 'Healthy / Required Intervals',
                  value: `${healthyCount} / ${requiredConsecutive}`,
                  mono: true,
                },
                {
                  key: 'Synthetic Probe',
                  value: verification.probe_result
                    ? `${verification.probe_result.success_count ?? 0}/${verification.probe_result.total_count ?? 0} HTTP 200 (p95 ${fmtMs(verification.probe_result.p95_latency_ms)})`
                    : '—',
                  mono: true,
                },
                {
                  key: 'Load Comparability (RPS)',
                  value: `Pre: ${verification.pre_metrics?.gateway?.rps ?? '—'} RPS · Post: ${verification.post_metrics?.gateway?.rps ?? '—'} RPS`,
                  mono: true,
                },
                {
                  key: 'Verifier Version',
                  value: verification.verifier_version ?? '—',
                  mono: true,
                },
              ]}
            />

            {/* Rolling Intervals Strip */}
            <div className="stack-sm">
              <strong>Rolling Intervals</strong>
              {samples.length === 0 ? (
                <p style={{ margin: 0 }}>
                  Waiting for first evaluation interval…
                </p>
              ) : (
                <div className="row-wrap" data-testid="rolling-intervals-strip">
                  {samples.map((s) => {
                    const cls = classifyInterval(s);
                    return (
                      <span
                        key={s.interval_index}
                        className={`status-badge ${cls.cls}`}
                        aria-label={`Interval ${s.interval_index}: ${cls.label}`}
                      >
                        <span aria-hidden="true">{cls.icon}</span>
                        <span>
                          #{s.interval_index} {cls.label}
                          {s.failure_reason ? ` (${s.failure_reason})` : ''}
                        </span>
                      </span>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Pre vs Post Comparison Table */}
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Service / Metric</th>
                    <th scope="col">Pre-Action Baseline</th>
                    <th scope="col">Post-Action</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>Target Error Rate</td>
                    <td className="mono">
                      {fmtPct(verification.pre_metrics?.target?.error_rate)}
                    </td>
                    <td className="mono">
                      {fmtPct(verification.post_metrics?.target?.error_rate)}
                    </td>
                  </tr>
                  <tr>
                    <td>Target p95 Latency</td>
                    <td className="mono">
                      {fmtMs(verification.pre_metrics?.target?.p95_latency_ms)}
                    </td>
                    <td className="mono">
                      {fmtMs(verification.post_metrics?.target?.p95_latency_ms)}
                    </td>
                  </tr>
                  <tr>
                    <td>Gateway Error Rate</td>
                    <td className="mono">
                      {fmtPct(verification.pre_metrics?.gateway?.error_rate)}
                    </td>
                    <td className="mono">
                      {fmtPct(verification.post_metrics?.gateway?.error_rate)}
                    </td>
                  </tr>
                  <tr>
                    <td>Gateway p95 Latency</td>
                    <td className="mono">
                      {fmtMs(verification.pre_metrics?.gateway?.p95_latency_ms)}
                    </td>
                    <td className="mono">
                      {fmtMs(
                        verification.post_metrics?.gateway?.p95_latency_ms
                      )}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </>
        )}
      </Section>
    </div>
  );
};
