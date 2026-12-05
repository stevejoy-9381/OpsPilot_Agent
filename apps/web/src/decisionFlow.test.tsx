import {
  act,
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
import App, { createAppQueryClient } from './App';

const RUN_ID = '11111111-1111-4111-8111-111111111111';
const PLAN_ID = '22222222-2222-4222-8222-222222222222';
const TENANT_ID = '33333333-3333-4333-8333-333333333333';
const USER_ID = '44444444-4444-4444-8444-444444444444';
const PLAN_HASH = 'a'.repeat(64);

function makeRun(status = 'needs_review', version = 3) {
  return {
    id: RUN_ID,
    tenant_id: TENANT_ID,
    incident_id: '55555555-5555-4555-8555-555555555555',
    case_id: 'S1',
    status,
    resolution: status === 'escalated' ? 'escalated' : null,
    version,
    remaining_calls: 4,
    max_calls: 8,
    last_error: null,
    proposed_plan_id: PLAN_ID,
    created_at: '2026-11-25T16:00:00Z',
    updated_at: '2026-11-25T16:01:00Z',
  };
}

function makeReview(status = 'proposed') {
  return {
    plan_id: PLAN_ID,
    run_id: RUN_ID,
    tenant_id: TENANT_ID,
    status,
    target_id: 'lab-orders',
    service: 'orders',
    action: 'rollback_service',
    current_version: 'v1.3.0',
    target_version: 'v1.2.0',
    rollback_route: 'Re-deploy orders v1.3.0',
    diagnosis: {
      category: 'bad_deploy',
      mechanism: 'connection_pool_exhaustion',
      service: 'orders',
      capped_confidence: 0.9,
      model_label: 'high',
      outcome_kind: 'diagnosed',
      outcome_reason: 'concluded_by_model',
    },
    evidence: [],
    ledger_summary: { leading_hypothesis_id: 'hyp_01', rivals_considered: [] },
    policy_results: { policy_version: 'v1', checks_passed: [] },
    expires_at: new Date(Date.now() + 600_000).toISOString(),
    plan_hash: PLAN_HASH,
    model_note: { label: 'untrusted model text', text: 'Note' },
    what_would_change: { label: 'untrusted model text', text: 'Change' },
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

describe('Approval & Rejection Decision Flow', () => {
  it('sends ONLY {decision, submitted_plan_hash, reason} with If-Match, Idempotency-Key, CSRF, and blocks double click', async () => {
    document.cookie = 'csrftoken=csrf-abc';
    let postCount = 0;
    let capturedBody: Record<string, unknown> | null = null;
    let capturedHeaders: Record<string, string | null> = {};
    let runState = makeRun('needs_review', 3);
    let planState = makeReview('proposed');

    server.use(
      http.get(`/runs/${RUN_ID}`, () => HttpResponse.json(runState)),
      http.get(`/plans/${PLAN_ID}/review`, () => HttpResponse.json(planState)),
      http.get(`/plans/${PLAN_ID}/decision`, () =>
        HttpResponse.json({
          plan_id: PLAN_ID,
          run_id: RUN_ID,
          approval_id: '77777777-7777-4777-8777-777777777777',
          reviewer_id: USER_ID,
          decision: 'approve',
          submitted_plan_hash: PLAN_HASH,
          reason: 'Verified',
          plan_status: 'approved',
          run_status: 'approved',
          run_version: 4,
          decided_at: '2026-11-25T16:10:00Z',
        })
      ),
      http.post(`/plans/${PLAN_ID}/decisions`, async ({ request }) => {
        postCount += 1;
        capturedBody = (await request.json()) as Record<string, unknown>;
        capturedHeaders = {
          ifMatch: request.headers.get('If-Match'),
          idempotencyKey: request.headers.get('Idempotency-Key'),
          requestedWith: request.headers.get('X-Requested-With'),
          csrfToken: request.headers.get('X-CSRF-Token'),
        };
        await new Promise((r) => setTimeout(r, 40));
        runState = makeRun('approved', 4);
        planState = makeReview('approved');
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

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=review`);
    render(<App queryClient={createAppQueryClient()} />);

    fireEvent.change(await screen.findByLabelText(/Reason/i), {
      target: { value: 'Verified' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Approve Plan/i }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Expires At/i)).toBeInTheDocument();

    const confirmBtn = within(dialog).getByRole('button', {
      name: /Confirm Approve/i,
    });
    // Rapid double click
    fireEvent.click(confirmBtn);
    fireEvent.click(confirmBtn);

    expect(
      await screen.findByText(/Approved\. Waiting for the broker to execute/i)
    ).toBeInTheDocument();
    expect(postCount).toBe(1);
    expect(Object.keys(capturedBody ?? {}).sort()).toEqual([
      'decision',
      'reason',
      'submitted_plan_hash',
    ]);
    expect(capturedBody).toEqual({
      decision: 'approve',
      submitted_plan_hash: PLAN_HASH,
      reason: 'Verified',
    });
    expect(capturedHeaders.ifMatch).toBe('3');
    expect(capturedHeaders.idempotencyKey).toBeTruthy();
    expect(capturedHeaders.requestedWith).toBe('OpsPilotApp');
    expect(capturedHeaders.csrfToken).toBe('csrf-abc');
  });

  it('checks GET /plans/{id}/decision on network failure and reuses Idempotency-Key on retry', async () => {
    const keys: string[] = [];
    let decisionCheckCount = 0;

    server.use(
      http.get(`/runs/${RUN_ID}`, () => HttpResponse.json(makeRun())),
      http.get(`/plans/${PLAN_ID}/review`, () => HttpResponse.json(makeReview())),
      http.get(`/plans/${PLAN_ID}/decision`, () => {
        decisionCheckCount += 1;
        return HttpResponse.json({ detail: 'not found' }, { status: 404 });
      }),
      http.post(`/plans/${PLAN_ID}/decisions`, ({ request }) => {
        keys.push(request.headers.get('Idempotency-Key') ?? '');
        if (keys.length === 1) {
          return HttpResponse.error();
        }
        return HttpResponse.json({
          plan_id: PLAN_ID,
          run_id: RUN_ID,
          approval_id: '77777777-7777-4777-8777-777777777777',
          decision: 'approve',
          plan_status: 'approved',
          run_status: 'approved',
          run_version: 4,
          decided_at: '2026-11-25T16:10:00Z',
          idempotent_replay: false,
        });
      })
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=review`);
    render(<App queryClient={createAppQueryClient()} />);

    fireEvent.click(await screen.findByRole('button', { name: /Approve Plan/i }));
    fireEvent.click(
      await screen.findByRole('button', { name: /Confirm Approve/i })
    );

    const retryBtn = await screen.findByRole('button', {
      name: /Retry Same Attempt/i,
    });
    expect(decisionCheckCount).toBe(1);

    fireEvent.click(retryBtn);
    expect(
      await screen.findByText(/Approved\. Waiting for the broker to execute/i)
    ).toBeInTheDocument();
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBe(keys[1]);
  });

  it('rejects with hostile reason rendered inert after success', async () => {
    const hostileReason = '<script>alert(1)</script> Bad deploy';
    let runState = makeRun('needs_review', 3);
    let planState = makeReview('proposed');

    server.use(
      http.get(`/runs/${RUN_ID}`, () => HttpResponse.json(runState)),
      http.get(`/plans/${PLAN_ID}/review`, () => HttpResponse.json(planState)),
      http.get(`/plans/${PLAN_ID}/decision`, () =>
        HttpResponse.json({
          plan_id: PLAN_ID,
          run_id: RUN_ID,
          approval_id: '77777777-7777-4777-8777-777777777777',
          reviewer_id: USER_ID,
          decision: 'reject',
          submitted_plan_hash: PLAN_HASH,
          reason: hostileReason,
          plan_status: 'rejected',
          run_status: 'escalated',
          run_version: 4,
          decided_at: '2026-11-25T16:10:00Z',
        })
      ),
      http.post(`/plans/${PLAN_ID}/decisions`, () => {
        runState = makeRun('escalated', 4);
        planState = makeReview('rejected');
        return HttpResponse.json({
          plan_id: PLAN_ID,
          run_id: RUN_ID,
          approval_id: '77777777-7777-4777-8777-777777777777',
          decision: 'reject',
          plan_status: 'rejected',
          run_status: 'escalated',
          run_version: 4,
          decided_at: '2026-11-25T16:10:00Z',
          idempotent_replay: false,
        });
      })
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=review`);
    const { container } = render(<App queryClient={createAppQueryClient()} />);

    fireEvent.change(await screen.findByLabelText(/Reason/i), {
      target: { value: hostileReason },
    });
    fireEvent.click(screen.getByRole('button', { name: /Reject & Escalate/i }));
    fireEvent.click(
      await screen.findByRole('button', { name: /Confirm Reject/i })
    );

    expect(
      await screen.findByText(/Rejected — run transitioned to escalated/i)
    ).toBeInTheDocument();
    expect(container.querySelector('script')).toBeNull();
  });

  it('handles every typed ApprovalService error, preserves reason text, and reloads when required', async () => {
    const typedCases: {
      status: number;
      code: string;
      details?: Record<string, unknown>;
      headers?: Record<string, string>;
      expectMsg: RegExp;
      expectReload: boolean;
    }[] = [
      {
        status: 409,
        code: 'plan_hash_mismatch',
        expectMsg: /plan hash on your screen no longer matches/i,
        expectReload: true,
      },
      {
        status: 409,
        code: 'plan_not_proposed',
        expectMsg: /no longer in "proposed" status/i,
        expectReload: true,
      },
      {
        status: 409,
        code: 'run_not_in_review',
        expectMsg: /no longer in "needs_review" status/i,
        expectReload: true,
      },
      {
        status: 409,
        code: 'concurrent_modification',
        details: { expected_version: 3, actual_version: 4 },
        expectMsg: /expected version 3, current 4/i,
        expectReload: true,
      },
      {
        status: 410,
        code: 'plan_expired',
        expectMsg: /approval window has expired/i,
        expectReload: true,
      },
      {
        status: 409,
        code: 'stale_target',
        details: { expected_version: 'v1.3.0', live_version: 'v1.4.0' },
        expectMsg: /Target version changed from v1\.3\.0 to v1\.4\.0/i,
        expectReload: true,
      },
      {
        status: 409,
        code: 'already_decided',
        expectMsg: /already been recorded/i,
        expectReload: true,
      },
      {
        status: 409,
        code: 'idempotency_conflict',
        expectMsg: /already used with a different decision or reason/i,
        expectReload: true,
      },
      {
        status: 503,
        code: 'target_state_unavailable',
        expectMsg: /Could not verify live target state/i,
        expectReload: false,
      },
      {
        status: 403,
        code: 'forbidden',
        expectMsg: /do not have permission/i,
        expectReload: false,
      },
      {
        status: 404,
        code: 'not_found',
        expectMsg: /Plan or run not found/i,
        expectReload: false,
      },
      {
        status: 429,
        code: 'rate_limited',
        headers: { 'Retry-After': '15' },
        expectMsg: /Please wait 15s/i,
        expectReload: false,
      },
    ];

    for (const tc of typedCases) {
      let reviewFetches = 0;
      server.use(
        http.get(`/runs/${RUN_ID}`, () => HttpResponse.json(makeRun())),
        http.get(`/plans/${PLAN_ID}/review`, () => {
          reviewFetches += 1;
          return HttpResponse.json(makeReview());
        }),
        http.post(`/plans/${PLAN_ID}/decisions`, () =>
          HttpResponse.json(
            {
              detail: tc.code,
              error: {
                code: tc.code,
                message: tc.code,
                details: tc.details ?? {},
              },
            },
            { status: tc.status, headers: tc.headers }
          )
        )
      );

      window.history.pushState({}, '', `/runs/${RUN_ID}?tab=review`);
      const { unmount } = render(<App queryClient={createAppQueryClient()} />);

      const reasonBox = (await screen.findByLabelText(
        /Reason/i
      )) as HTMLTextAreaElement;
      fireEvent.change(reasonBox, { target: { value: 'Keep my reason' } });
      const fetchesBeforeSubmit = reviewFetches;

      fireEvent.click(screen.getByRole('button', { name: /Approve Plan/i }));
      fireEvent.click(
        await screen.findByRole('button', { name: /Confirm Approve/i })
      );

      expect(await screen.findByText(tc.expectMsg)).toBeInTheDocument();
      // Reviewer's reason text is preserved
      expect(reasonBox.value).toBe('Keep my reason');

      if (tc.expectReload) {
        await waitFor(() =>
          expect(reviewFetches).toBeGreaterThan(fetchesBeforeSubmit)
        );
      } else {
        await act(async () => {
          await new Promise((r) => setTimeout(r, 10));
        });
        expect(reviewFetches).toBe(fetchesBeforeSubmit);
      }
      unmount();
    }
  });
});
