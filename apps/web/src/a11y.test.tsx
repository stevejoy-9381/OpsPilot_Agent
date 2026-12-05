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
import { axe } from 'vitest-axe';
import App, { createAppQueryClient } from './App';

const RUN_ID = '11111111-1111-4111-8111-111111111111';
const PLAN_ID = '22222222-2222-4222-8222-222222222222';
const TENANT_ID = '33333333-3333-4333-8333-333333333333';
const USER_ID = '44444444-4444-4444-8444-444444444444';

const server = setupServer(
  http.get('/readyz', () =>
    HttpResponse.json({ status: 'ok', components: { postgres: 'ok', redis: 'ok' } })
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
    HttpResponse.json({ items: [], next_cursor: null, has_more: false })
  ),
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
      gate_rejection_count: 0,
      created_at: '2026-11-25T16:00:00Z',
      updated_at: '2026-11-25T16:01:00Z',
    })
  ),
  http.get(`/runs/${RUN_ID}/evidence`, () => HttpResponse.json([])),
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
      summary: 'Summary',
      payload: { rows: [] },
      source_version: 'v1',
      content_hash: 'c'.repeat(64),
      created_at: '2026-11-25T16:00:05Z',
    })
  ),
  http.get(`/runs/${RUN_ID}/verification`, () =>
    HttpResponse.json({ detail: 'not found' }, { status: 404 })
  ),
  http.get(`/runs/${RUN_ID}/events`, () =>
    HttpResponse.json({ items: [], last_seq: 0, has_more: false })
  ),
  http.get(`/plans/${PLAN_ID}/review`, () =>
    HttpResponse.json({
      plan_id: PLAN_ID,
      run_id: RUN_ID,
      tenant_id: TENANT_ID,
      status: 'proposed',
      action: 'rollback_service',
      service: 'orders',
      current_version: 'v1.1.0',
      target_version: 'v1.0.0',
      evidence: [],
      ledger_summary: { rivals_considered: [] },
      policy_results: { policy_version: 'v1', checks_passed: [] },
      expires_at: new Date(Date.now() + 60_000).toISOString(),
      plan_hash: 'a'.repeat(64),
      model_note: { label: 'untrusted model text', text: 'Note' },
      what_would_change: { label: 'untrusted model text', text: 'Change' },
    })
  )
);

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }));
afterEach(() => {
  server.resetHandlers();
  window.history.pushState({}, '', '/');
});
afterAll(() => server.close());

describe('Accessibility (axe-core) across all screens and dialog states', () => {
  it.each([
    ['/runs', /Investigation Runs/i],
    [`/runs/${RUN_ID}?tab=timeline`, /Run Event Timeline/i],
    [`/runs/${RUN_ID}?tab=evidence`, /Quarantined Evidence/i],
    [`/runs/${RUN_ID}?tab=hypotheses`, /Hypotheses/i],
    [`/runs/${RUN_ID}?tab=execution`, /Broker Execution/i],
    [`/runs/${RUN_ID}?tab=verification`, /Independent Recovery Verification/i],
    [`/runs/${RUN_ID}/evidence/ev_1`, /Evidence: ev_1/i],
    ['/403', /403 — Access Denied/i],
    ['/404', /404 — Resource Not Found/i],
  ])('has zero axe violations on %s', async (route, readyText) => {
    window.history.pushState({}, '', route);
    const { container, unmount } = render(
      <App queryClient={createAppQueryClient()} />
    );
    await screen.findByRole('heading', { name: readyText }, { timeout: 4000 });
    const results = await axe(container);
    expect(results.violations).toHaveLength(0);
    unmount();
  });

  it('has zero axe violations with DecisionConfirmDialog open', async () => {
    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=review`);
    const { container } = render(<App queryClient={createAppQueryClient()} />);
    fireEvent.click(await screen.findByRole('button', { name: /Approve Plan/i }));
    await screen.findByRole('dialog');
    const results = await axe(container);
    expect(results.violations).toHaveLength(0);
  });
});
