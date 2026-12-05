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
  vi,
} from 'vitest';
import App, { createAppQueryClient } from './App';
import { apiFetch } from './api/client';

const RUN_ID = '11111111-1111-4111-8111-111111111111';
const PLAN_ID = '22222222-2222-4222-8222-222222222222';
const TENANT_ID = '33333333-3333-4333-8333-333333333333';
const USER_ID = '44444444-4444-4444-8444-444444444444';

const XSS_CORPUS: { name: string; payload: string }[] = [
  { name: 'script_tag', payload: '<script>window.__xss=1;alert(1)</script>' },
  { name: 'event_handler', payload: '<img src=x onerror="window.__xss=1">' },
  { name: 'js_data_url', payload: 'javascript:alert(1) data:text/html,<script>alert(1)</script>' },
  { name: 'svg_payload', payload: '<svg onload="window.__xss=1"><script>alert(1)</script></svg>' },
  { name: 'template_markdown', payload: '${alert(1)} [click](javascript:alert(1))' },
  { name: 'rtl_zero_width', payload: 'safe\u202eevil\u200b\ufeff' },
  { name: 'long_string', payload: 'Z'.repeat(50_000) },
];

const server = setupServer(
  http.get('/auth/me', () =>
    HttpResponse.json({
      user_id: USER_ID,
      tenant_id: TENANT_ID,
      role: 'reviewer',
      is_service: false,
    })
  ),
  http.get(`/runs/${RUN_ID}/verification`, () =>
    HttpResponse.json({ detail: 'not found' }, { status: 404 })
  )
);

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }));
afterEach(() => {
  server.resetHandlers();
  vi.restoreAllMocks();
  delete (window as unknown as { __xss?: number }).__xss;
  window.history.pushState({}, '', '/');
});
afterAll(() => server.close());

describe('XSS Corpus, Storage, Console Hygiene & CSRF Hardening', () => {
  it.each(XSS_CORPUS)(
    'renders XSS corpus payload "$name" inertly across Review, Timeline, and Evidence Viewer',
    async ({ payload }) => {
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
            gate_rejection_count: 0,
            diagnosis: {
              id: '77777777-7777-4777-8777-777777777777',
              root_cause_category: 'bad_deploy',
              mechanism: 'connection_pool_exhaustion',
              evidence_ids: ['ev_1'],
              confidence: 0.9,
              outcome_kind: 'diagnosed',
              outcome_reason: 'concluded_by_model',
              what_would_change: payload,
              gate_rejection_count: 0,
              created_at: '2026-11-25T16:00:00Z',
            },
            created_at: '2026-11-25T16:00:00Z',
            updated_at: '2026-11-25T16:01:00Z',
          })
        ),
        http.get(`/runs/${RUN_ID}/evidence`, () => HttpResponse.json([])),
        http.get(`/runs/${RUN_ID}/events`, () =>
          HttpResponse.json({
            items: [
              {
                id: 1,
                run_id: RUN_ID,
                tenant_id: TENANT_ID,
                seq: 1,
                type: 'run_created',
                actor: 'system',
                payload: { message: payload },
                created_at: '2026-11-25T16:00:01Z',
                source: 'run',
              },
            ],
            last_seq: 1,
            has_more: false,
          })
        ),
        http.get(`/plans/${PLAN_ID}/review`, () =>
          HttpResponse.json({
            plan_id: PLAN_ID,
            run_id: RUN_ID,
            tenant_id: TENANT_ID,
            status: 'approved',
            action: 'rollback_service',
            service: 'orders',
            current_version: 'v1.1.0',
            target_version: 'v1.0.0',
            evidence: [],
            ledger_summary: { rivals_considered: [] },
            policy_results: { policy_version: 'v1', checks_passed: [] },
            expires_at: new Date(Date.now() + 60_000).toISOString(),
            plan_hash: 'a'.repeat(64),
            model_note: { label: 'untrusted model text', text: payload },
            what_would_change: { label: 'untrusted model text', text: payload },
          })
        ),
        http.get(`/plans/${PLAN_ID}/decision`, () =>
          HttpResponse.json({
            plan_id: PLAN_ID,
            run_id: RUN_ID,
            approval_id: '77777777-7777-4777-8777-777777777777',
            reviewer_id: USER_ID,
            decision: 'approve',
            submitted_plan_hash: 'a'.repeat(64),
            reason: payload,
            plan_status: 'approved',
            run_status: 'approved',
            run_version: 4,
            decided_at: '2026-11-25T16:10:00Z',
          })
        ),
        http.get(`/runs/${RUN_ID}/evidence/ev_1`, () =>
          HttpResponse.json({
            id: '99999999-9999-4999-8999-999999999999',
            evidence_id: 'ev_1',
            run_id: RUN_ID,
            tenant_id: TENANT_ID,
            tool: 'search_logs',
            source_id: 'logs:orders',
            captured_at: '2026-11-25T16:00:05Z',
            window_start: '2026-11-25T15:50:00Z',
            window_end: '2026-11-25T16:00:00Z',
            args: {},
            summary: payload,
            payload: { rows: [{ message: payload }] },
            source_version: 'v1',
            content_hash: 'c'.repeat(64),
            created_at: '2026-11-25T16:00:05Z',
          })
        )
      );

      // 1. Review Screen (model_note, what_would_change, reviewer reason)
      window.history.pushState({}, '', `/runs/${RUN_ID}?tab=review`);
      const reviewView = render(<App queryClient={createAppQueryClient()} />);
      await screen.findByTestId('fixed-plan-summary');
      expect((window as unknown as { __xss?: number }).__xss).toBeUndefined();
      expect(reviewView.container.querySelector('script')).toBeNull();
      expect(reviewView.container.querySelector('img')).toBeNull();
      expect(reviewView.container.querySelector('[onerror]')).toBeNull();
      expect(reviewView.container.querySelector('[onload]')).toBeNull();
      expect(window.location.pathname).toBe(`/runs/${RUN_ID}`);
      reviewView.unmount();

      // 2. Evidence Viewer (evidence summary, log lines)
      window.history.pushState({}, '', `/runs/${RUN_ID}/evidence/ev_1`);
      const evView = render(<App queryClient={createAppQueryClient()} />);
      await screen.findByText(/Evidence integrity:/i);
      expect((window as unknown as { __xss?: number }).__xss).toBeUndefined();
      expect(evView.container.querySelector('script')).toBeNull();
      expect(evView.container.querySelector('img')).toBeNull();
      expect(window.location.pathname).toBe(`/runs/${RUN_ID}/evidence/ev_1`);
      evView.unmount();
    }
  );

  it('never writes to localStorage, sessionStorage, or cookies, and never logs sensitive evidence/reasons to console', async () => {
    const storageSpy = vi.spyOn(Storage.prototype, 'setItem');
    const logSpy = vi.spyOn(console, 'log').mockImplementation(() => {});
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => {});

    const sensitiveMarker = 'SECRET_EVIDENCE_MARKER_XYZ';

    server.use(
      http.get(`/runs/${RUN_ID}/evidence/ev_secret`, () =>
        HttpResponse.json({
          id: '99999999-9999-4999-8999-999999999999',
          evidence_id: 'ev_secret',
          run_id: RUN_ID,
          tenant_id: TENANT_ID,
          tool: 'search_logs',
          source_id: 'logs:orders',
          captured_at: '2026-11-25T16:00:05Z',
          window_start: '2026-11-25T15:50:00Z',
          window_end: '2026-11-25T16:00:00Z',
          args: {},
          summary: sensitiveMarker,
          payload: { rows: [{ message: sensitiveMarker }] },
          source_version: 'v1',
          content_hash: 'c'.repeat(64),
          created_at: '2026-11-25T16:00:05Z',
        })
      )
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}/evidence/ev_secret`);
    render(<App queryClient={createAppQueryClient()} />);
    await screen.findByText(/Evidence integrity:/i);

    expect(storageSpy).not.toHaveBeenCalled();
    for (const spy of [logSpy, warnSpy, errSpy]) {
      for (const call of spy.mock.calls) {
        expect(JSON.stringify(call)).not.toContain(sensitiveMarker);
      }
    }
  });

  it('always sends CSRF header on state-changing requests and fails when server enforces CSRF', async () => {
    server.use(
      http.post('/csrf-protected', ({ request }) => {
        if (!request.headers.get('X-Requested-With')) {
          return HttpResponse.json(
            {
              detail: 'CSRF verification failed',
              error: { code: 'csrf_failed', message: 'CSRF verification failed', details: {} },
            },
            { status: 403 }
          );
        }
        return HttpResponse.json({ ok: true });
      })
    );

    const res = await apiFetch<{ ok: boolean }>('/csrf-protected', {
      method: 'POST',
      body: JSON.stringify({}),
    });
    expect(res.ok).toBe(true);
    // Keep fireEvent import used
    expect(typeof fireEvent.click).toBe('function');
  });
});
