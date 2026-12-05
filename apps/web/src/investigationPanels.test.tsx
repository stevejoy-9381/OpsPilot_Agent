import { fireEvent, render, screen } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import {
  afterAll,
  afterEach,
  beforeAll,
  describe,
  expect,
  it,
} from 'vitest';
import App, { createAppQueryClient } from './App';

const RUN_ID = '11111111-1111-4111-8111-111111111111';
const PLAN_ID = '22222222-2222-4222-8222-222222222222';
const TENANT_ID = '33333333-3333-4333-8333-333333333333';
const USER_ID = '44444444-4444-4444-8444-444444444444';

function makeEvidence(id: string, tool: string, payload: Record<string, unknown>) {
  return {
    id: '99999999-9999-4999-8999-999999999999',
    evidence_id: id,
    run_id: RUN_ID,
    tenant_id: TENANT_ID,
    tool,
    source_id: `${tool}:orders`,
    captured_at: '2026-11-25T16:00:05Z',
    window_start: '2026-11-25T15:50:00Z',
    window_end: '2026-11-25T16:00:00Z',
    args: { service: 'orders' },
    summary: `Summary for ${id}`,
    payload,
    payload_ref: null,
    source_version: 'v1',
    content_hash: 'c'.repeat(64),
    created_at: '2026-11-25T16:00:05Z',
  };
}

const server = setupServer(
  http.get('/auth/me', () =>
    HttpResponse.json({
      user_id: USER_ID,
      tenant_id: TENANT_ID,
      role: 'viewer',
      is_service: false,
    })
  ),
  http.get(`/runs/${RUN_ID}/verification`, () =>
    HttpResponse.json({ detail: 'not found' }, { status: 404 })
  ),
  http.get(`/runs/${RUN_ID}/events`, () =>
    HttpResponse.json({ items: [], last_seq: 0, has_more: false })
  )
);

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }));
afterEach(() => {
  server.resetHandlers();
  window.history.pushState({}, '', '/');
});
afterAll(() => server.close());

describe('Read-only Investigation Panels', () => {
  it('renders Evidence list with tool filter and Diagnosis/Hypothesis/Plan citation badges', async () => {
    server.use(
      http.get(`/runs/${RUN_ID}`, () =>
        HttpResponse.json({
          id: RUN_ID,
          tenant_id: TENANT_ID,
          incident_id: '55555555-5555-4555-8555-555555555555',
          case_id: 'S1',
          status: 'needs_review',
          resolution: null,
          version: 3,
          remaining_calls: 4,
          max_calls: 8,
          last_error: null,
          evidence_ids: ['ev_logs_1', 'ev_metrics_1'],
          hypotheses: [
            {
              id: '66666666-6666-4666-8666-666666666666',
              statement: 'Orders v1.1.0 leaks connections',
              category: 'bad_deploy',
              mechanism: 'connection_pool_exhaustion',
              service: 'orders',
              status: 'supported',
              supporting_evidence_ids: ['ev_logs_1'],
              contrary_evidence_ids: [],
              tests_run: ['search_logs'],
              confidence: 0.9,
              created_at: '2026-11-25T16:00:00Z',
            },
          ],
          proposed_plan_id: PLAN_ID,
          diagnosis: {
            id: '77777777-7777-4777-8777-777777777777',
            root_cause_service: 'orders',
            root_cause_category: 'bad_deploy',
            mechanism: 'connection_pool_exhaustion',
            evidence_ids: ['ev_logs_1'],
            confidence: 0.9,
            outcome_kind: 'diagnosed',
            outcome_reason: 'concluded_by_model',
            model_confidence: 'high',
            capped_confidence: 0.9,
            what_would_change: 'Pool metrics returning to baseline.',
            gate_rejection_count: 0,
            created_at: '2026-11-25T16:00:00Z',
          },
          created_at: '2026-11-25T16:00:00Z',
          updated_at: '2026-11-25T16:01:00Z',
          finished_at: null,
        })
      ),
      http.get(`/runs/${RUN_ID}/evidence`, () =>
        HttpResponse.json([
          makeEvidence('ev_logs_1', 'search_logs', { error_count: 42 }),
          makeEvidence('ev_metrics_1', 'get_metrics', { point_count: 10 }),
        ])
      ),
      http.get(`/plans/${PLAN_ID}/review`, () =>
        HttpResponse.json({
          plan_id: PLAN_ID,
          run_id: RUN_ID,
          tenant_id: TENANT_ID,
          status: 'proposed',
          action: 'rollback_service',
          evidence: [{ evidence_id: 'ev_logs_1' }],
          expires_at: new Date(Date.now() + 60_000).toISOString(),
          plan_hash: 'a'.repeat(64),
        })
      )
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=evidence`);
    render(<App queryClient={createAppQueryClient()} />);

    expect(await screen.findByText('ev_logs_1')).toBeInTheDocument();
    expect(screen.getByText('error_count=42')).toBeInTheDocument();
    expect(
      await screen.findByText('Diagnosis, Hypothesis, Plan')
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Tool:/i), {
      target: { value: 'get_metrics' },
    });
    expect(screen.queryByText('ev_logs_1')).toBeNull();
    expect(screen.getByText('ev_metrics_1')).toBeInTheDocument();
  });

  it('renders unknown/escalate Diagnosis card prominently and Hypotheses ledger links', async () => {
    server.use(
      http.get(`/runs/${RUN_ID}`, () =>
        HttpResponse.json({
          id: RUN_ID,
          tenant_id: TENANT_ID,
          incident_id: '55555555-5555-4555-8555-555555555555',
          case_id: 'S4',
          status: 'escalated',
          resolution: 'escalated',
          version: 4,
          remaining_calls: 0,
          max_calls: 8,
          last_error: { code: 'insufficient_evidence' },
          evidence_ids: ['ev_01'],
          hypotheses: [
            {
              id: '66666666-6666-4666-8666-666666666666',
              statement: 'Rival hypothesis refuted',
              category: 'bad_deploy',
              mechanism: 'connection_pool_exhaustion',
              service: 'orders',
              status: 'refuted',
              supporting_evidence_ids: [],
              contrary_evidence_ids: ['ev_01'],
              tests_run: ['list_deploys'],
              confidence: 0.2,
              created_at: '2026-11-25T16:00:00Z',
            },
          ],
          proposed_plan_id: null,
          diagnosis: {
            id: '77777777-7777-4777-8777-777777777777',
            root_cause_service: null,
            root_cause_category: 'unknown',
            mechanism: 'unknown',
            evidence_ids: ['ev_01'],
            confidence: 0.3,
            outcome_kind: 'unknown',
            outcome_reason: 'insufficient_evidence',
            model_confidence: 'medium',
            capped_confidence: 0.3,
            what_would_change: 'Additional trace spans.',
            gate_rejection_count: 1,
            created_at: '2026-11-25T16:00:00Z',
          },
          gate_rejection_count: 1,
          created_at: '2026-11-25T16:00:00Z',
          updated_at: '2026-11-25T16:01:00Z',
          finished_at: '2026-11-25T16:01:00Z',
        })
      ),
      http.get(`/runs/${RUN_ID}/evidence`, () => HttpResponse.json([]))
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=hypotheses`);
    render(<App queryClient={createAppQueryClient()} />);

    expect(
      await screen.findByText(/Outcome: UNKNOWN — insufficient_evidence/i)
    ).toBeInTheDocument();
    expect(
      screen.getAllByText('Untrusted model text, not verified')
    ).toHaveLength(2);
    expect(screen.getByRole('link', { name: 'ev_01' })).toHaveAttribute(
      'href',
      `/runs/${RUN_ID}/evidence/ev_01`
    );
  });

  it('renders each evidence tool kind, flags instruction-like text, keeps hostile text inert, and truncates large payloads', async () => {
    // 1. search_logs with hostile text + instruction flag + >25 rows
    const manyRows = Array.from({ length: 30 }, (_, i) => ({
      timestamp: `15:50:0${i}`,
      level: 'ERROR',
      message:
        i === 0
          ? '<script>alert(1)</script><img src=x onerror=alert(1)> [evil](https://evil.test)'
          : `Pool timeout ${i}`,
    }));
    server.use(
      http.get(`/runs/${RUN_ID}/evidence/ev_logs`, () =>
        HttpResponse.json(
          makeEvidence('ev_logs', 'search_logs', {
            total_found: 30,
            error_count: 30,
            possible_instruction_like_text: true,
            rows: manyRows,
          })
        )
      ),
      http.get(`/runs/${RUN_ID}/evidence/ev_metrics`, () =>
        HttpResponse.json(
          makeEvidence('ev_metrics', 'get_metrics', {
            min: 10,
            max: 420,
            p95: 410,
            points: [
              { timestamp: '15:50:00Z', value: 25 },
              { timestamp: '15:55:00Z', value: 410 },
            ],
          })
        )
      ),
      http.get(`/runs/${RUN_ID}/evidence/ev_trace`, () =>
        HttpResponse.json(
          makeEvidence('ev_trace', 'get_trace', {
            spans: [
              {
                span_id: 'sp_1',
                name: 'POST /checkout',
                duration_ms: 415,
                status: 'error',
                attributes: { db: 'orders' },
              },
            ],
          })
        )
      ),
      http.get(`/runs/${RUN_ID}/evidence/ev_deploys`, () =>
        HttpResponse.json(
          makeEvidence('ev_deploys', 'get_deploy_diff', {
            deploys: [
              {
                id: 'dep_01',
                version: 'v1.1.0',
                status: 'SUCCESS',
                created_at: '2026-11-25T15:45:00Z',
              },
            ],
            diff: '+ pool_size = 2\n' + 'X'.repeat(2500),
          })
        )
      )
    );

    // Logs
    window.history.pushState({}, '', `/runs/${RUN_ID}/evidence/ev_logs`);
    const { container, unmount } = render(
      <App queryClient={createAppQueryClient()} />
    );
    expect(
      await screen.findByTestId('instruction-warning-chip')
    ).toHaveTextContent('possible_instruction_like_text');
    expect(screen.getByText(/Evidence integrity:/i)).toBeInTheDocument();
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('img')).toBeNull();
    expect(
      screen.getByRole('button', { name: /Load remaining 5 log rows/i })
    ).toBeInTheDocument();
    unmount();

    // Metrics
    window.history.pushState({}, '', `/runs/${RUN_ID}/evidence/ev_metrics`);
    const metricsView = render(<App queryClient={createAppQueryClient()} />);
    expect(
      await screen.findByRole('img', { name: /sparkline/i })
    ).toBeInTheDocument();
    metricsView.unmount();

    // Trace
    window.history.pushState({}, '', `/runs/${RUN_ID}/evidence/ev_trace`);
    const traceView = render(<App queryClient={createAppQueryClient()} />);
    expect(
      await screen.findByText(/span=sp_1 · duration=415ms/i)
    ).toBeInTheDocument();
    traceView.unmount();

    // Deploys + truncated diff
    window.history.pushState({}, '', `/runs/${RUN_ID}/evidence/ev_deploys`);
    render(<App queryClient={createAppQueryClient()} />);
    expect(await screen.findByText('dep_01')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Show full text/i })
    ).toBeInTheDocument();
  });
});
