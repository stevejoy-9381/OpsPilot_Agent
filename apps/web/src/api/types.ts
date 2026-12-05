import type { components } from './schema';

export type LoginRequest = components['schemas']['LoginRequest'];
export type LoginResponse = components['schemas']['LoginResponse'];
export type MeResponse = components['schemas']['MeResponse'];

export type RunListItem = components['schemas']['RunListItem'] & {
  service?: string | null;
  severity?: string | null;
  plan_expires_at?: string | null;
};
export type RunListResponse = components['schemas']['RunListResponse'];
export type RunDetailResponse = components['schemas']['RunDetailResponse'];
export type HypothesisSummary = components['schemas']['HypothesisSummary'] & {
  tests_run?: string[];
};
export type DiagnosisSummary = components['schemas']['DiagnosisSummary'];
export type ExecutionSummary = components['schemas']['ExecutionSummary'];
export type ExecutionAuditEntry = components['schemas']['ExecutionAuditEntry'];

export type EvidenceResponse = components['schemas']['EvidenceResponse'];

export interface RunEventResponse {
  id: number;
  run_id: string;
  tenant_id: string;
  seq: number;
  type: string;
  actor: string;
  payload: Record<string, unknown>;
  created_at: string;
  source?: string;
  execution_id?: string | null;
}

export interface RunEventListResponse {
  items: RunEventResponse[];
  last_seq: number;
  has_more: boolean;
}

export type PlanResponse = components['schemas']['PlanResponse'];
export type PlanReviewResponse = components['schemas']['PlanReviewResponse'];
export type PlanDecisionRequest = components['schemas']['PlanDecisionRequest'];
export type PlanDecisionResponse = components['schemas']['PlanDecisionResponse'];
export type PlanDecisionReadResponse = components['schemas']['PlanDecisionReadResponse'];
export type ReviewDiagnosisSummary = components['schemas']['ReviewDiagnosisSummary'];
export type ReviewEvidenceItem = components['schemas']['ReviewEvidenceItem'];
export type ReviewLedgerRival = components['schemas']['ReviewLedgerRival'];
export type ReviewPolicyCheck = components['schemas']['ReviewPolicyCheck'];
export type UntrustedTextField = components['schemas']['UntrustedTextField'];

export interface ErrorDetail {
  code: string;
  message: string;
  details: Record<string, unknown>;
}

export interface ErrorEnvelope {
  detail: string;
  error: ErrorDetail;
}

export type ComponentStatus = 'ok' | 'degraded';

export interface ReadyzResponse {
  status: ComponentStatus;
  components: {
    postgres: ComponentStatus;
    redis: ComponentStatus;
  };
}

/** Verification contract from docs/verifier_design.md (pending Feature 10 API wiring). */
export interface VerificationMetricsSnapshot {
  error_rate?: number;
  p95_latency_ms?: number;
  rps?: number;
  request_count?: number;
}

export interface VerificationSample {
  interval_index: number;
  window_start: string;
  window_end: string;
  interval_healthy: boolean;
  failure_reason?: string | null;
  target_state?: Record<string, unknown>;
  metrics_snapshot?: {
    gateway?: VerificationMetricsSnapshot;
    target?: VerificationMetricsSnapshot;
  };
  probe_result?: {
    success_count?: number;
    total_count?: number;
    p95_latency_ms?: number;
  };
}

export interface VerificationResultView {
  status?: 'pending' | 'running' | 'completed';
  verdict: 'recovered' | 'not_recovered' | 'inconclusive';
  reason: string;
  verifier_version?: string;
  started_at?: string | null;
  deadline_at?: string | null;
  settle_seconds?: number;
  interval_seconds?: number;
  required_consecutive?: number;
  pre_metrics?: {
    gateway?: VerificationMetricsSnapshot;
    target?: VerificationMetricsSnapshot;
  };
  post_metrics?: {
    gateway?: VerificationMetricsSnapshot;
    target?: VerificationMetricsSnapshot;
  };
  probe_result?: {
    success_count?: number;
    total_count?: number;
    p95_latency_ms?: number;
  };
  samples?: VerificationSample[];
}

export type RunWithVerification = RunDetailResponse & {
  verification?: VerificationResultView | null;
};


export interface TraceSpanView {
  trace_id: string;
  span_id: string;
  parent_span_id: string | null;
  execution_id: string | null;
  kind: string;
  name: string;
  started_at: string;
  ended_at: string;
  duration_ms: number;
  status: string;
  error_code: string | null;
  attributes: Record<string, string | number | boolean>;
}

export interface RunTraceResponse {
  run_id: string;
  trace_id: string;
  spans: TraceSpanView[];
}

export interface LLMCallSummaryView {
  id: string;
  run_id: string;
  node: string;
  step_index: number;
  purpose: string;
  provider: string;
  model: string;
  model_version: string | null;
  prompt_version: string;
  prompt_hash: string;
  input_tokens: number;
  output_tokens: number;
  thinking_tokens: number;
  cached_tokens: number;
  latency_ms: number;
  attempt: number;
  finish_reason: string | null;
  error_type: string | null;
  request_id: string | null;
  started_at: string;
  ended_at: string;
  has_payload: boolean;
  purged_at: string | null;
}

export interface LLMCallPayloadView {
  id: string;
  run_id: string;
  untrusted: boolean;
  label: string;
  prompt_redacted: string | null;
  response_redacted: string | null;
  purged_at: string | null;
}

export interface RunCostView {
  run_id: string;
  eval_batch_id: string | null;
  computed_at: string | null;
  price_table_version: string;
  checked_on: string | null;
  billed_cost_usd: string | null;
  notional_cost_usd: string | null;
  wasted_cost_usd: string | null;
  input_tokens: number;
  output_tokens: number;
  thinking_tokens: number;
  llm_calls: number;
  provider_errors: number;
  node_latency_p50_ms: Record<string, number>;
  node_latency_p95_ms: Record<string, number>;
  total_wall_ms: number | null;
  tool_calls: number;
  verifier_ms: number | null;
  usage_incomplete: boolean;
  cost_basis_note: string;
}
