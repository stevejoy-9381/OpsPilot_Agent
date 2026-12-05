import { act, fireEvent, render, screen } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import {
  afterAll,
  afterEach,
  beforeAll,
  describe,
  expect,
  it,
  vi,
} from 'vitest';
import App, { createAppQueryClient } from './App';

const RUN_ID = '11111111-1111-4111-8111-111111111111';
const PLAN_ID = '22222222-2222-4222-8222-222222222222';
const TENANT_ID = '33333333-3333-4333-8333-333333333333';
const USER_ID = '44444444-4444-4444-8444-444444444444';

function makeReview(overrides: Record<string, unknown> = {}) {
  return {
    plan_id: PLAN_ID,
    run_id: RUN_ID,
    tenant_id: TENANT_ID,
    status: 'proposed',
    target_id: 'lab-orders',
    service: 'orders',
    action: 'rollback_service',
    current_version: 'v1.3.0',
    target_version: 'v1.2.0',
    rollback_route: 'Re-deploy orders v1.3.0 (new proposal required)',
    diagnosis: {
      category: 'bad_deploy',
      mechanism: 'connection_pool_exhaustion',
      service: 'orders',
      culprit_deploy_id: 'dep_130',
      capped_confidence: 0.9,
      model_label: 'high',
      outcome_kind: 'diagnosed',
      outcome_reason: 'concluded_by_model',
    },
    evidence: [
      {
        evidence_id: 'ev_logs_1',
        tool: 'search_logs',
        source: 'logs:orders',
        window_start: '2026-11-25T15:50:00Z',
        window_end: '2026-11-25T16:00:00Z',
        numeric_summary: { error_count: 42 },
        evidence_url: `/runs/${RUN_ID}/evidence/ev_logs_1`,
      },
    ],
    ledger_summary: {
      leading_hypothesis_id: 'hyp_01',
      rivals_considered: [
        {
          hypothesis_id: 'hyp_02',
          category: 'dependency_failure',
          mechanism: 'dependency_timeout',
          service: 'inventory',
          status: 'refuted',
          refuting_evidence_ids: ['ev_logs_1'],
        },
      ],
    },
    policy_results: {
      policy_version: 'v1',
      checks_passed: [
        {
          rule_id: 'P1',
          code: 'diagnosis_required',
          passed: true,
          inputs: { outcome_kind: 'diagnosed' },
        },
      ],
    },
    expires_at: new Date(Date.now() + 60_000).toISOString(),
    plan_hash: 'a'.repeat(64),
    model_note: {
      label: 'untrusted model text',
      text: '<script>alert(1)</script> HOSTILE MODEL HEADLINE',
    },
    what_would_change: {
      label: 'untrusted model text',
      text: 'Pool returning to baseline.',
    },
    ...overrides,
  };
}

const server = setupServer(
  http.get('/auth/me', () =>
    HttpResponse.json({
      user_id: USER_ID,
      tenant_id: TENANT_ID,
      role: 'reviewer',
      is_service: false,
    })
  ),
  http.get(`/runs/${RUN_ID}/evidence`, () => HttpResponse.json([])),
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
  vi.useRealTimers();
  window.history.pushState({}, '', '/');
});
afterAll(() => server.close());

describe('Review Screen Contract', () => {
  it('renders S1 fixed-template headline (never model text), P1-P10 inputs, and keeps hostile note inert', async () => {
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
          proposed_plan_id: PLAN_ID,
          created_at: '2026-11-25T16:00:00Z',
          updated_at: '2026-11-25T16:01:00Z',
        })
      ),
      http.get(`/plans/${PLAN_ID}/review`, () => HttpResponse.json(makeReview()))
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=review`);
    const { container } = render(<App queryClient={createAppQueryClient()} />);

    const headline = await screen.findByTestId('fixed-plan-summary');
    expect(headline).toHaveTextContent(
      'Roll back orders from v1.3.0 to v1.2.0. This changes the lab service only.'
    );
    expect(headline).not.toHaveTextContent('HOSTILE MODEL HEADLINE');
    expect(container.querySelector('script')).toBeNull();
    expect(screen.getByText('{"outcome_kind":"diagnosed"}')).toBeInTheDocument();
  });

  it('shows "Expired (the server decides)" when countdown reaches zero without hiding plan', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const shortExpiry = new Date(Date.now() + 2000).toISOString();

    server.use(
      http.get(`/runs/${RUN_ID}`, () =>
        HttpResponse.json({
          id: RUN_ID,
          tenant_id: TENANT_ID,
          incident_id: '55555555-5555-4555-8555-555555555555',
          status: 'needs_review',
          version: 3,
          remaining_calls: 4,
          max_calls: 8,
          proposed_plan_id: PLAN_ID,
          created_at: '2026-11-25T16:00:00Z',
          updated_at: '2026-11-25T16:01:00Z',
        })
      ),
      http.get(`/plans/${PLAN_ID}/review`, () =>
        HttpResponse.json(makeReview({ expires_at: shortExpiry }))
      )
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=review`);
    render(<App queryClient={createAppQueryClient()} />);

    await screen.findByTestId('fixed-plan-summary');

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
    });

    expect(
      screen.getByText('Expired (the server decides)')
    ).toBeInTheDocument();
    expect(screen.getByTestId('fixed-plan-summary')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Approve Plan/i })
    ).toBeDisabled();
  });

  it('shows recorded decision read-only when run is no longer in needs_review', async () => {
    server.use(
      http.get(`/runs/${RUN_ID}`, () =>
        HttpResponse.json({
          id: RUN_ID,
          tenant_id: TENANT_ID,
          incident_id: '55555555-5555-4555-8555-555555555555',
          status: 'approved',
          version: 4,
          remaining_calls: 4,
          max_calls: 8,
          proposed_plan_id: PLAN_ID,
          created_at: '2026-11-25T16:00:00Z',
          updated_at: '2026-11-25T16:01:00Z',
        })
      ),
      http.get(`/plans/${PLAN_ID}/review`, () =>
        HttpResponse.json(makeReview({ status: 'approved' }))
      ),
      http.get(`/plans/${PLAN_ID}/decision`, () =>
        HttpResponse.json({
          plan_id: PLAN_ID,
          run_id: RUN_ID,
          approval_id: '77777777-7777-4777-8777-777777777777',
          reviewer_id: USER_ID,
          decision: 'approve',
          submitted_plan_hash: 'a'.repeat(64),
          reason: 'Verified pool leak in logs.',
          plan_status: 'approved',
          run_status: 'approved',
          run_version: 4,
          decided_at: '2026-11-25T16:10:00Z',
        })
      )
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=review`);
    render(<App queryClient={createAppQueryClient()} />);

    expect(
      await screen.findByRole(
        'heading',
        { name: /Recorded Decision/i },
        { timeout: 3000 }
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText('Verified pool leak in logs.')
    ).toBeInTheDocument();
  });

  it('renders no-plan variants for S4 (escalated) and false_alarm_closed', async () => {
    server.use(
      http.get(`/runs/${RUN_ID}`, () =>
        HttpResponse.json({
          id: RUN_ID,
          tenant_id: TENANT_ID,
          incident_id: '55555555-5555-4555-8555-555555555555',
          case_id: 'S4',
          status: 'completed',
          resolution: 'false_alarm_closed',
          version: 3,
          remaining_calls: 5,
          max_calls: 8,
          evidence_ids: ['ev_fa_1'],
          proposed_plan_id: null,
          diagnosis: {
            id: '77777777-7777-4777-8777-777777777777',
            root_cause_category: 'false_alarm',
            mechanism: 'none',
            evidence_ids: ['ev_fa_1'],
            confidence: 0.9,
            outcome_kind: 'diagnosed',
            outcome_reason: 'false_alarm_no_action',
            created_at: '2026-11-25T16:00:00Z',
          },
          created_at: '2026-11-25T16:00:00Z',
          updated_at: '2026-11-25T16:01:00Z',
        })
      )
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=review`);
    render(<App queryClient={createAppQueryClient()} />);

    expect(
      await screen.findByText(/No Action Plan — Closed Automatically/i)
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'ev_fa_1' })).toBeInTheDocument();
  });

  it('shows staleness banner when run.version or plan_hash changes on refetch', async () => {
    let version = 3;
    let hash = 'a'.repeat(64);
    const qc = createAppQueryClient();

    server.use(
      http.get(`/runs/${RUN_ID}`, () =>
        HttpResponse.json({
          id: RUN_ID,
          tenant_id: TENANT_ID,
          incident_id: '55555555-5555-4555-8555-555555555555',
          status: 'needs_review',
          version,
          remaining_calls: 4,
          max_calls: 8,
          proposed_plan_id: PLAN_ID,
          created_at: '2026-11-25T16:00:00Z',
          updated_at: '2026-11-25T16:01:00Z',
        })
      ),
      http.get(`/plans/${PLAN_ID}/review`, () =>
        HttpResponse.json(makeReview({ plan_hash: hash }))
      )
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=review`);
    render(<App queryClient={qc} />);

    await screen.findByTestId('fixed-plan-summary');

    version = 4;
    hash = 'b'.repeat(64);
    await act(async () => {
      await qc.invalidateQueries({ queryKey: ['run', RUN_ID] });
      await qc.invalidateQueries({ queryKey: ['plan-review', PLAN_ID] });
    });

    expect(await screen.findByTestId('plan-stale-banner')).toHaveTextContent(
      'This plan changed since you opened it'
    );
    expect(
      screen.getByRole('button', { name: /Approve Plan/i })
    ).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: /Reload New Plan/i }));
    expect(screen.queryByTestId('plan-stale-banner')).toBeNull();
  });
});
