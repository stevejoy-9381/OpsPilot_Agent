import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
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
import { axe } from 'vitest-axe';
import App, { createAppQueryClient } from './App';

const RUN_ID = '11111111-1111-4111-8111-111111111111';
const PLAN_ID = '22222222-2222-4222-8222-222222222222';
const TENANT_ID = '33333333-3333-4333-8333-333333333333';
const USER_ID = '44444444-4444-4444-8444-444444444444';
const PLAN_HASH = 'a'.repeat(64);

const futureIso = () => new Date(Date.now() + 10 * 60 * 1000).toISOString();

function makeRun(overrides: Record<string, unknown> = {}) {
  return {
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
    evidence_ids: ['ev_logs_7fd9'],
    hypotheses: [],
    proposed_plan_id: PLAN_ID,
    diagnosis: null,
    ledger_summary: null,
    gate_rejection_count: 0,
    execution: null,
    created_at: '2026-11-25T16:00:00Z',
    updated_at: '2026-11-25T16:05:00Z',
    finished_at: null,
    ...overrides,
  };
}

function makeReview(overrides: Record<string, unknown> = {}) {
  return {
    plan_id: PLAN_ID,
    run_id: RUN_ID,
    tenant_id: TENANT_ID,
    status: 'proposed',
    target_id: 'lab-orders',
    service: 'orders',
    action: 'rollback_service',
    current_version: 'v1.1.0',
    target_version: 'v1.0.0',
    rollback_route: 'Re-deploy orders v1.1.0 (new proposal required)',
    diagnosis: {
      category: 'bad_deploy',
      mechanism: 'connection_pool_exhaustion',
      service: 'orders',
      culprit_deploy_id: 'dep_01',
      capped_confidence: 0.9,
      model_label: 'high',
      outcome_kind: 'diagnosed',
      outcome_reason: 'concluded_by_model',
    },
    evidence: [
      {
        evidence_id: 'ev_logs_7fd9',
        tool: 'search_logs',
        source: 'logs:orders',
        window_start: '2026-11-25T15:50:00Z',
        window_end: '2026-11-25T16:00:00Z',
        numeric_summary: { error_count: 42 },
        evidence_url: `/runs/${RUN_ID}/evidence/ev_logs_7fd9`,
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
          refuting_evidence_ids: ['ev_logs_7fd9'],
        },
      ],
    },
    policy_results: {
      policy_version: 'v1',
      checks_passed: [
        { rule_id: 'P1', code: 'diagnosis_required', passed: true, inputs: {} },
        { rule_id: 'P2', code: 'action_consistent_with_diagnosis', passed: true, inputs: {} },
      ],
    },
    expires_at: futureIso(),
    plan_hash: PLAN_HASH,
    model_note: {
      label: 'untrusted model text',
      text: '<img src=x onerror=alert(1)> Orders v1.1.0 pool leak',
    },
    what_would_change: {
      label: 'untrusted model text',
      text: 'Pool metrics returning to baseline.',
    },
    ...overrides,
  };
}

const server = setupServer(
  http.get('/readyz', () =>
    HttpResponse.json({
      status: 'ok',
      components: { postgres: 'ok', redis: 'ok' },
    })
  ),
  http.get('/auth/me', () =>
    HttpResponse.json({
      user_id: USER_ID,
      tenant_id: TENANT_ID,
      role: 'reviewer',
      is_service: false,
    })
  ),
  http.get('/runs', () =>
    HttpResponse.json({
      items: [
        makeRun({ id: RUN_ID, status: 'needs_review' }),
        makeRun({
          id: '66666666-6666-4666-8666-666666666666',
          status: 'completed',
          resolution: 'false_alarm_closed',
        }),
      ],
      next_cursor: null,
      has_more: false,
    })
  ),
  http.get(`/runs/${RUN_ID}`, () => HttpResponse.json(makeRun())),
  http.get(`/runs/${RUN_ID}/evidence`, () => HttpResponse.json([])),
  http.get(`/runs/${RUN_ID}/events`, () =>
    HttpResponse.json({ items: [], last_seq: 0, has_more: false })
  ),
  http.get(`/plans/${PLAN_ID}/review`, () => HttpResponse.json(makeReview()))
);

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }));
afterEach(() => {
  server.resetHandlers();
  window.history.pushState({}, '', '/');
});
afterAll(() => server.close());

function renderAt(path: string) {
  window.history.pushState({}, '', path);
  return render(<App queryClient={createAppQueryClient()} />);
}

describe('OpsPilot Web UI', () => {
  it('renders /login with system health status and passes axe', async () => {
    server.use(
      http.get('/auth/me', () =>
        HttpResponse.json({ detail: 'Not authenticated' }, { status: 401 })
      )
    );
    const { container } = renderAt('/login');

    expect(
      await screen.findByRole('heading', { name: /Sign in to OpsPilot/i })
    ).toBeInTheDocument();
    expect(await screen.findByTestId('overall-status')).toHaveTextContent('ok');

    const results = await axe(container);
    expect(results.violations).toHaveLength(0);
  });

  it('always displays resolution on completed runs in /runs', async () => {
    const { container } = renderAt('/runs');

    expect(
      await screen.findByText(/Completed — false_alarm_closed/i)
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Status: Needs Review')).toBeInTheDocument();

    const results = await axe(container);
    expect(results.violations).toHaveLength(0);
  });

  it('renders zero decision controls for viewer role (UI hides for usability; server is authority)', async () => {
    server.use(
      http.get('/auth/me', () =>
        HttpResponse.json({
          user_id: USER_ID,
          tenant_id: TENANT_ID,
          role: 'viewer',
          is_service: false,
        })
      )
    );

    renderAt(`/runs/${RUN_ID}?tab=review`);

    expect(await screen.findByText('rollback_service')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Approve Plan/i })).toBeNull();
    expect(
      screen.queryByRole('button', { name: /Reject & Escalate/i })
    ).toBeNull();
    expect(screen.queryByRole('button', { name: /Cancel Run/i })).toBeNull();
  });

  it('renders untrusted model text strictly as plain text without HTML execution', async () => {
    const { container } = renderAt(`/runs/${RUN_ID}?tab=review`);

    const noteText = await screen.findByText(
      /<img src=x onerror=alert\(1\)> Orders v1\.1\.0 pool leak/
    );
    expect(noteText).toBeInTheDocument();
    expect(container.querySelector('img')).toBeNull();
  });

  it('completes keyboard/click approval with If-Match and Idempotency-Key and passes axe', async () => {
    let capturedIfMatch: string | null = null;
    let capturedIdempKey: string | null = null;
    let capturedRequestedWith: string | null = null;

    server.use(
      http.post(`/plans/${PLAN_ID}/decisions`, async ({ request }) => {
        capturedIfMatch = request.headers.get('If-Match');
        capturedIdempKey = request.headers.get('Idempotency-Key');
        capturedRequestedWith = request.headers.get('X-Requested-With');
        return HttpResponse.json({
          plan_id: PLAN_ID,
          run_id: RUN_ID,
          approval_id: '77777777-7777-4777-8777-777777777777',
          decision: 'approve',
          plan_status: 'approved',
          run_status: 'approved',
          run_version: 4,
          action_execution_id: '88888888-8888-4888-8888-888888888888',
          action_key: 'b'.repeat(64),
          decided_at: '2026-11-25T16:10:00Z',
          idempotent_replay: false,
        });
      })
    );

    const { container } = renderAt(`/runs/${RUN_ID}?tab=review`);

    const approveBtn = await screen.findByRole('button', {
      name: /Approve Plan/i,
    });
    expect(approveBtn).toBeEnabled();

    const results = await axe(container);
    expect(results.violations).toHaveLength(0);

    fireEvent.click(approveBtn);

    const dialog = await screen.findByRole('dialog');
    expect(
      within(dialog).getByText(new RegExp(PLAN_HASH.slice(0, 12)))
    ).toBeInTheDocument();

    fireEvent.click(
      within(dialog).getByRole('button', { name: /Confirm Approve/i })
    );

    expect(
      await screen.findByText(/Approved\. Waiting for the broker to execute/i)
    ).toBeInTheDocument();
    expect(capturedIfMatch).toBe('3');
    expect(capturedIdempKey).toBeTruthy();
    expect(capturedRequestedWith).toBe('OpsPilotApp');
  });

  it('reuses the exact same Idempotency-Key on Retry Same Attempt after 503', async () => {
    const seenKeys: string[] = [];

    server.use(
      http.post(`/plans/${PLAN_ID}/decisions`, ({ request }) => {
        seenKeys.push(request.headers.get('Idempotency-Key') ?? '');
        if (seenKeys.length === 1) {
          return HttpResponse.json(
            {
              detail: 'Target unavailable',
              error: {
                code: 'target_state_unavailable',
                message: 'Target unavailable',
                details: {},
              },
            },
            { status: 503 }
          );
        }
        return HttpResponse.json({
          plan_id: PLAN_ID,
          run_id: RUN_ID,
          approval_id: '77777777-7777-4777-8777-777777777777',
          decision: 'approve',
          plan_status: 'approved',
          run_status: 'approved',
          run_version: 4,
          action_execution_id: null,
          action_key: null,
          decided_at: '2026-11-25T16:10:00Z',
          idempotent_replay: false,
        });
      })
    );

    renderAt(`/runs/${RUN_ID}?tab=review`);

    fireEvent.click(
      await screen.findByRole('button', { name: /Approve Plan/i })
    );
    fireEvent.click(
      await screen.findByRole('button', { name: /Confirm Approve/i })
    );

    const retryBtn = await screen.findByRole('button', {
      name: /Retry Same Attempt/i,
    });
    fireEvent.click(retryBtn);

    expect(
      await screen.findByText(/Approved\. Waiting for the broker to execute/i)
    ).toBeInTheDocument();
    expect(seenKeys).toHaveLength(2);
    expect(seenKeys[0]).toBe(seenKeys[1]);
  });

  it('requires non-empty reason on reject and disables approve when expired locally', async () => {
    renderAt(`/runs/${RUN_ID}?tab=review`);

    fireEvent.click(
      await screen.findByRole('button', { name: /Reject & Escalate/i })
    );
    expect(
      await screen.findByText(/reason is required to reject/i)
    ).toBeInTheDocument();

    // Now test locally expired plan
    server.use(
      http.get(`/plans/${PLAN_ID}/review`, () =>
        HttpResponse.json(
          makeReview({ expires_at: new Date(Date.now() - 5000).toISOString() })
        )
      )
    );
    renderAt(`/runs/${RUN_ID}?tab=review`);
    await waitFor(async () => {
      const btns = await screen.findAllByRole('button', {
        name: /Approve Plan/i,
      });
      expect(btns[btns.length - 1]).toBeDisabled();
    });
  });
});
