import { ApiError } from './client';

export interface DecisionErrorGuidance {
  code: string;
  message: string;
  reloadPlan: boolean;
  retrySameAttempt: boolean;
  nextAction: string;
}

export function mapDecisionError(err: unknown): DecisionErrorGuidance {
  if (!(err instanceof ApiError) || err.code === 'network_error') {
    return {
      code: 'network_error',
      message:
        'Network error while submitting decision. No confirmation was received.',
      reloadPlan: false,
      retrySameAttempt: true,
      nextAction: 'Retry the same attempt (reuses Idempotency-Key).',
    };
  }

  const code = err.code;
  const details = err.details;

  switch (code) {
    case 'plan_hash_mismatch':
      return {
        code,
        message:
          'The plan hash on your screen no longer matches the server record. Reloading the latest plan.',
        reloadPlan: true,
        retrySameAttempt: false,
        nextAction: 'Review the reloaded plan and hash before deciding.',
      };
    case 'plan_not_proposed':
    case 'plan_superseded':
    case 'invalid_plan_status':
      return {
        code,
        message:
          'This plan is no longer in "proposed" status and cannot be decided.',
        reloadPlan: true,
        retrySameAttempt: false,
        nextAction: 'Inspect the updated plan or run status.',
      };
    case 'run_not_in_review':
      return {
        code,
        message: 'This run is no longer in "needs_review" status.',
        reloadPlan: true,
        retrySameAttempt: false,
        nextAction: 'View the updated run status on Timeline or Execution.',
      };
    case 'concurrent_modification': {
      const exp = details.expected_version ?? '?';
      const act = details.actual_version ?? '?';
      return {
        code,
        message: `The run was updated while you were reviewing it (expected version ${String(exp)}, current ${String(act)}). Reloading latest state.`,
        reloadPlan: true,
        retrySameAttempt: false,
        nextAction: 'Re-verify facts and run version, then re-submit if still in review.',
      };
    }
    case 'plan_expired':
      return {
        code,
        message:
          "This plan's approval window has expired. The run has been escalated.",
        reloadPlan: true,
        retrySameAttempt: false,
        nextAction: 'Start a new investigation run if remediation is still needed.',
      };
    case 'stale_target': {
      const exp = details.expected_version ?? '?';
      const live = details.live_version ?? '?';
      return {
        code,
        message: `Target version changed from ${String(exp)} to ${String(live)} before approval. This plan is superseded and the run is escalated.`,
        reloadPlan: true,
        retrySameAttempt: false,
        nextAction: 'Start a new investigation run against the live target version.',
      };
    }
    case 'already_decided':
    case 'decision_conflict':
      return {
        code,
        message: 'A decision has already been recorded for this plan.',
        reloadPlan: true,
        retrySameAttempt: false,
        nextAction: 'Review the recorded decision.',
      };
    case 'idempotency_conflict':
      return {
        code,
        message:
          'This request key was already used with a different decision or reason. Resetting attempt.',
        reloadPlan: true,
        retrySameAttempt: false,
        nextAction: 'Review the current state and start a fresh attempt if needed.',
      };
    case 'target_state_unavailable':
      return {
        code,
        message: 'Could not verify live target state. No decision was recorded.',
        reloadPlan: false,
        retrySameAttempt: true,
        nextAction: 'Retry the same attempt or refresh.',
      };
    case 'separation_of_duties_violation':
      return {
        code,
        message: 'Separation of duties: you cannot approve a run you created.',
        reloadPlan: false,
        retrySameAttempt: false,
        nextAction: 'Another reviewer in your tenant must decide this plan.',
      };
    case 'csrf_failed':
      return {
        code,
        message: 'Security check failed. Refresh the page and try again.',
        reloadPlan: false,
        retrySameAttempt: false,
        nextAction: 'Refresh the page to renew your CSRF cookie.',
      };
    case 'forbidden':
      return {
        code,
        message: 'You do not have permission to decide plans.',
        reloadPlan: false,
        retrySameAttempt: false,
        nextAction: 'Sign in with a reviewer or admin account.',
      };
    case 'not_found':
      return {
        code,
        message: 'Plan or run not found.',
        reloadPlan: false,
        retrySameAttempt: false,
        nextAction: 'Return to the run list.',
      };
    case 'rate_limited': {
      const waitMsg =
        details.retryAfter !== undefined
          ? ` Please wait ${String(details.retryAfter)}s and try again.`
          : ' Please wait a moment and try again.';
      return {
        code,
        message: `Too many decision attempts.${waitMsg}`,
        reloadPlan: false,
        retrySameAttempt: true,
        nextAction: 'Wait briefly and retry the same attempt.',
      };
    }
    case 'unauthorized':
      return {
        code,
        message: 'Your session has expired. Please sign in again.',
        reloadPlan: false,
        retrySameAttempt: false,
        nextAction: 'Sign in again to continue.',
      };
    default:
      return {
        code,
        message: err.message || 'An unexpected error occurred.',
        reloadPlan: false,
        retrySameAttempt: false,
        nextAction: 'Refresh the run and try again.',
      };
  }
}
