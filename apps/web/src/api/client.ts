import type {
  ErrorEnvelope,
  EvidenceResponse,
  LoginRequest,
  LoginResponse,
  MeResponse,
  PlanDecisionReadResponse,
  PlanDecisionRequest,
  PlanDecisionResponse,
  PlanReviewResponse,
  ReadyzResponse,
  RunEventListResponse,
  RunListResponse,
  RunTraceResponse,
  RunCostView,
  LLMCallSummaryView,
  LLMCallPayloadView,
  RunWithVerification,
  VerificationResultView,
} from './types';

export class ApiError extends Error {
  public code: string;
  public details: Record<string, unknown>;

  constructor(
    public status: number,
    public statusText: string,
    public data?: unknown
  ) {
    const envelope = data as Partial<ErrorEnvelope> | undefined;
    const code =
      envelope?.error?.code ??
      (status === 0 ? 'network_error' : `http_${status}`);
    const details: Record<string, unknown> = envelope?.error?.details
      ? { ...envelope.error.details }
      : {};
    const msg =
      envelope?.error?.message ??
      envelope?.detail ??
      `API Error ${status}: ${statusText}`;
    super(msg);
    this.name = 'ApiError';
    this.code = code;
    this.details = details;
  }
}

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL !== undefined &&
  import.meta.env.VITE_API_BASE_URL !== ''
    ? import.meta.env.VITE_API_BASE_URL
    : '';

let sessionExpiredHandler: (() => void) | null = null;

export function setSessionExpiredHandler(handler: (() => void) | null): void {
  sessionExpiredHandler = handler;
}

export function getCookie(name: string): string | null {
  if (typeof document === 'undefined') return null;
  const prefix = `${name}=`;
  const parts = document.cookie.split(';');
  for (const part of parts) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return null;
}

const MUTATING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

export function buildApiUrl(endpoint: string): string {
  const normalizedBase = API_BASE_URL.replace(/\/$/, '');
  const normalizedEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
  return `${normalizedBase}${normalizedEndpoint}`;
}

export async function apiFetch<T>(
  endpoint: string,
  options?: RequestInit & { skipAuthRedirect?: boolean }
): Promise<T> {
  const url = buildApiUrl(endpoint);
  const method = (options?.method ?? 'GET').toUpperCase();
  const headers = new Headers(options?.headers);

  if (!headers.has('Content-Type') && options?.body !== undefined) {
    headers.set('Content-Type', 'application/json');
  }

  if (MUTATING_METHODS.has(method)) {
    headers.set('X-Requested-With', 'OpsPilotApp');
    const csrf = getCookie('csrftoken');
    if (csrf) {
      headers.set('X-CSRF-Token', csrf);
    }
  }

  let response: Response;
  try {
    response = await fetch(url, {
      ...options,
      method,
      credentials: 'include',
      headers,
    });
  } catch (err) {
    const msg =
      err instanceof Error ? err.message : 'Network request failed';
    throw new ApiError(0, 'Network Error', {
      detail: msg,
      error: { code: 'network_error', message: msg, details: {} },
    });
  }

  const contentType = response.headers.get('content-type');
  const isJson = contentType && contentType.includes('application/json');
  const data = isJson ? await response.json() : await response.text();

  if (response.status === 401 && !options?.skipAuthRedirect) {
    sessionExpiredHandler?.();
  }

  // /readyz returns 503 when degraded; that payload is still a valid response
  if (!response.ok && !(endpoint === '/readyz' && response.status === 503)) {
    const apiErr = new ApiError(response.status, response.statusText, data);
    if (response.status === 429) {
      const retryAfter = response.headers.get('Retry-After');
      if (retryAfter) {
        const parsed = Number(retryAfter);
        apiErr.details.retryAfter = Number.isFinite(parsed)
          ? parsed
          : retryAfter;
        apiErr.message = `${apiErr.message} (Retry after ${retryAfter}s)`;
      }
    }
    throw apiErr;
  }

  return data as T;
}

export async function getReadyz(): Promise<ReadyzResponse> {
  return apiFetch<ReadyzResponse>('/readyz', { skipAuthRedirect: true });
}

export async function getMe(): Promise<MeResponse> {
  return apiFetch<MeResponse>('/auth/me', { skipAuthRedirect: true });
}

export async function login(payload: LoginRequest): Promise<LoginResponse> {
  return apiFetch<LoginResponse>('/auth/login', {
    method: 'POST',
    body: JSON.stringify(payload),
    skipAuthRedirect: true,
  });
}

export async function logout(): Promise<{ message: string }> {
  return apiFetch<{ message: string }>('/auth/logout', {
    method: 'POST',
    skipAuthRedirect: true,
  });
}

export interface ListRunsParams {
  status?: string;
  incident_id?: string;
  limit?: number;
  cursor?: string | null;
}

export async function listRuns(
  params: ListRunsParams = {}
): Promise<RunListResponse> {
  const qs = new URLSearchParams();
  if (params.status) qs.set('status', params.status);
  if (params.incident_id) qs.set('incident_id', params.incident_id);
  if (params.limit) qs.set('limit', String(params.limit));
  if (params.cursor) qs.set('cursor', params.cursor);
  const query = qs.toString();
  return apiFetch<RunListResponse>(query ? `/runs?${query}` : '/runs');
}

export async function getRun(runId: string): Promise<RunWithVerification> {
  return apiFetch<RunWithVerification>(`/runs/${encodeURIComponent(runId)}`);
}

export async function getRunVerification(
  runId: string
): Promise<VerificationResultView> {
  return apiFetch<VerificationResultView>(
    `/runs/${encodeURIComponent(runId)}/verification`
  );
}

export async function cancelRun(runId: string): Promise<RunWithVerification> {
  return apiFetch<RunWithVerification>(
    `/runs/${encodeURIComponent(runId)}/cancel`,
    { method: 'POST' }
  );
}

export async function listRunEvidence(
  runId: string
): Promise<EvidenceResponse[]> {
  return apiFetch<EvidenceResponse[]>(
    `/runs/${encodeURIComponent(runId)}/evidence`
  );
}

export async function getRunEvidenceItem(
  runId: string,
  evidenceId: string
): Promise<EvidenceResponse> {
  return apiFetch<EvidenceResponse>(
    `/runs/${encodeURIComponent(runId)}/evidence/${encodeURIComponent(evidenceId)}`
  );
}

export async function getRunEvents(
  runId: string,
  afterSeq = 0
): Promise<RunEventListResponse> {
  return apiFetch<RunEventListResponse>(
    `/runs/${encodeURIComponent(runId)}/events?after_seq=${afterSeq}`
  );
}

export async function getPlanReview(
  planId: string
): Promise<PlanReviewResponse> {
  return apiFetch<PlanReviewResponse>(
    `/plans/${encodeURIComponent(planId)}/review`
  );
}

export async function getPlanDecision(
  planId: string
): Promise<PlanDecisionReadResponse> {
  return apiFetch<PlanDecisionReadResponse>(
    `/plans/${encodeURIComponent(planId)}/decision`
  );
}

export async function submitPlanDecision(
  planId: string,
  payload: PlanDecisionRequest,
  headers: { ifMatch: number; idempotencyKey: string }
): Promise<PlanDecisionResponse> {
  return apiFetch<PlanDecisionResponse>(
    `/plans/${encodeURIComponent(planId)}/decisions`,
    {
      method: 'POST',
      headers: {
        'If-Match': String(headers.ifMatch),
        'Idempotency-Key': headers.idempotencyKey,
      },
      body: JSON.stringify(payload),
    }
  );
}


export async function getRunTrace(runId: string): Promise<RunTraceResponse> {
  return apiFetch<RunTraceResponse>(
    `/runs/${encodeURIComponent(runId)}/trace`
  );
}

export async function getRunLlmCalls(
  runId: string
): Promise<LLMCallSummaryView[]> {
  return apiFetch<LLMCallSummaryView[]>(
    `/runs/${encodeURIComponent(runId)}/llm-calls`
  );
}

export async function getLlmCallPayload(
  callId: string
): Promise<LLMCallPayloadView> {
  return apiFetch<LLMCallPayloadView>(
    `/llm-calls/${encodeURIComponent(callId)}/payload`
  );
}

export async function getRunCost(runId: string): Promise<RunCostView> {
  return apiFetch<RunCostView>(`/runs/${encodeURIComponent(runId)}/cost`);
}
