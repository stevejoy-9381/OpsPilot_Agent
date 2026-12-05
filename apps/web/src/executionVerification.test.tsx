import { render, screen } from '@testing-library/react';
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
import { ExecutionTab, VerificationTab } from './pages/ExecutionAndVerificationTabs';

const RUN_ID = '11111111-1111-4111-8111-111111111111';
const PLAN_ID = '22222222-2222-4222-8222-222222222222';
const TENANT_ID = '33333333-3333-4333-8333-333333333333';
const USER_ID = '44444444-4444-4444-8444-444444444444';

const server = setupServer(
  http.get('/auth/me', () =>
    HttpResponse.json({
      user_id: USER_ID,
      tenant_id: TENANT_ID,
      role: 'viewer',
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

describe('Execution & Verification Sections', () => {
  it('renders every execution status, uncertain/reconciled explanation, and typed refusal meaning', () => {
    const statuses = [
      'queued',
      'claimed',
      'dispatched',
      'acknowledged',
      'uncertain',
      'reconciled',
      'failed',
      'refused',
    ];

    for (const status of statuses) {
      const { unmount } = render(
        <ExecutionTab
          execution={{
            id: '88888888-8888-4888-8888-888888888888',
            plan_id: PLAN_ID,
            status,
            attempts: 1,
            refusal_code: status === 'refused' ? 'stale_target' : null,
            target_id: 'lab-orders',
            target_before_version: 'v1.3.0',
            target_after_version: status === 'acknowledged' ? 'v1.2.0' : null,
            created_at: '2026-11-25T16:10:00Z',
            audit_trail: [
              {
                time: '2026-11-25T16:10:01Z',
                who: 'broker',
                what: 'execution_claimed',
                evidence: { B1: 'pass', B8: 'v1.3.0' },
              },
            ],
          }}
        />
      );

      expect(screen.getByTestId('lab-only-notice')).toBeInTheDocument();
      expect(
        screen.getByLabelText(new RegExp(`Execution status:`, 'i'))
      ).toHaveTextContent(status);

      if (status === 'uncertain' || status === 'reconciled') {
        expect(
          screen.getByText(
            /The outcome was unclear; the system checked the real target state before doing anything else/i
          )
        ).toBeInTheDocument();
      }
      if (status === 'refused') {
        expect(screen.getByText(/Refusal Code: stale_target/i)).toBeInTheDocument();
        expect(
          screen.getByText(/Live target version changed since investigation/i)
        ).toBeInTheDocument();
      }
      unmount();
    }
  });

  it('renders verification verdict matrix: recovered+verified_recovery, inconclusive, relapse, and in-progress', () => {
    const baseRun = {
      id: RUN_ID,
      tenant_id: TENANT_ID,
      incident_id: '55555555-5555-4555-8555-555555555555',
      status: 'completed',
      resolution: 'verified_recovery',
      version: 6,
      remaining_calls: 4,
      max_calls: 8,
      gate_rejection_count: 0,
      created_at: '2026-11-25T16:00:00Z',
      updated_at: '2026-11-25T16:12:00Z',
    };

    // 1. recovered + verified_recovery -> green completed styling
    const { unmount: u1 } = render(
      <VerificationTab
        run={baseRun}
        verification={{
          verdict: 'recovered',
          reason: 'verified_recovery',
          verifier_version: 'v1:abc123',
          pre_metrics: {
            gateway: { error_rate: 0.28, p95_latency_ms: 420.5, rps: 19.8 },
            target: { error_rate: 0.31, p95_latency_ms: 410.0, rps: 19.8 },
          },
          post_metrics: {
            gateway: { error_rate: 0.0, p95_latency_ms: 34.0, rps: 20.1 },
            target: { error_rate: 0.0, p95_latency_ms: 24.5, rps: 20.1 },
          },
          probe_result: { success_count: 5, total_count: 5, p95_latency_ms: 33.0 },
          samples: [
            {
              interval_index: 1,
              window_start: '16:10:10Z',
              window_end: '16:10:25Z',
              interval_healthy: true,
            },
            {
              interval_index: 2,
              window_start: '16:10:25Z',
              window_end: '16:10:40Z',
              interval_healthy: true,
            },
          ],
        }}
      />
    );
    const greenBanner = screen.getByTestId('verification-verdict-banner');
    expect(greenBanner).toHaveTextContent(/Verdict: RECOVERED/i);
    expect(greenBanner.style.background).toContain('var(--st-completed-bg)');
    expect(screen.getByText('2 / 2')).toBeInTheDocument();
    u1();

    // 2. inconclusive (load_not_comparable) -> distinct warning, never green
    const { unmount: u2 } = render(
      <VerificationTab
        run={{ ...baseRun, status: 'escalated', resolution: 'escalated' }}
        verification={{
          verdict: 'inconclusive',
          reason: 'load_not_comparable',
          samples: [
            {
              interval_index: 1,
              window_start: '16:10:10Z',
              window_end: '16:10:25Z',
              interval_healthy: false,
              failure_reason: 'load_not_comparable',
            },
          ],
        }}
      />
    );
    const incBanner = screen.getByTestId('verification-verdict-banner');
    expect(incBanner).toHaveTextContent(/INCONCLUSIVE \(load_not_comparable\)/i);
    expect(incBanner).toHaveTextContent(/escalated to a human operator/i);
    expect(incBanner).toHaveClass('alert-warn');
    expect(screen.getByText(/#1 Not Comparable/i)).toBeInTheDocument();
    u2();

    // 3. not_recovered (relapse_detected)
    const { unmount: u3 } = render(
      <VerificationTab
        run={{ ...baseRun, status: 'escalated', resolution: 'escalated' }}
        verification={{
          verdict: 'not_recovered',
          reason: 'relapse_detected',
          samples: [
            {
              interval_index: 1,
              window_start: '16:10:10Z',
              window_end: '16:10:25Z',
              interval_healthy: true,
            },
            {
              interval_index: 2,
              window_start: '16:10:25Z',
              window_end: '16:10:40Z',
              interval_healthy: false,
              failure_reason: 'relapse_detected',
            },
          ],
        }}
      />
    );
    expect(screen.getByTestId('verification-verdict-banner')).toHaveClass(
      'alert-error'
    );
    expect(screen.getByText(/#2 Unhealthy \(relapse_detected\)/i)).toBeInTheDocument();
    u3();

    // 4. In-progress verifying
    render(
      <VerificationTab
        run={{ ...baseRun, status: 'verifying', resolution: null }}
        verification={{
          status: 'running',
          verdict: 'inconclusive',
          reason: 'pending',
          settle_seconds: 10,
          interval_seconds: 15,
          required_consecutive: 2,
          samples: [],
        }}
      />
    );
    expect(screen.getByText(/Verifying in progress:/i)).toBeInTheDocument();
    expect(
      screen.getByText(/10s settle window \+ 2 × 15s consecutive/i)
    ).toBeInTheDocument();
  });

  it('distinguishes completed false_alarm_closed vs verified_recovery final banners via GET /runs/{id}/verification', async () => {
    server.use(
      http.get(`/runs/${RUN_ID}`, () =>
        HttpResponse.json({
          id: RUN_ID,
          tenant_id: TENANT_ID,
          incident_id: '55555555-5555-4555-8555-555555555555',
          status: 'completed',
          resolution: 'false_alarm_closed',
          version: 4,
          remaining_calls: 5,
          max_calls: 8,
          created_at: '2026-11-25T16:00:00Z',
          updated_at: '2026-11-25T16:02:00Z',
        })
      ),
      http.get(`/runs/${RUN_ID}/verification`, () =>
        HttpResponse.json({ detail: 'not found' }, { status: 404 })
      )
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=verification`);
    const { unmount } = render(<App queryClient={createAppQueryClient()} />);

    expect(
      await screen.findByTestId('final-resolution-banner')
    ).toHaveTextContent(
      /Closed automatically as a false alarm — evidence shown; reopen is not available in this version/i
    );
    unmount();

    // Now verified_recovery
    server.use(
      http.get(`/runs/${RUN_ID}`, () =>
        HttpResponse.json({
          id: RUN_ID,
          tenant_id: TENANT_ID,
          incident_id: '55555555-5555-4555-8555-555555555555',
          status: 'completed',
          resolution: 'verified_recovery',
          version: 6,
          remaining_calls: 4,
          max_calls: 8,
          created_at: '2026-11-25T16:00:00Z',
          updated_at: '2026-11-25T16:12:00Z',
        })
      ),
      http.get(`/runs/${RUN_ID}/verification`, () =>
        HttpResponse.json({
          verdict: 'recovered',
          reason: 'verified_recovery',
          verifier_version: 'v1:abc123',
          samples: [],
        })
      )
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=verification`);
    render(<App queryClient={createAppQueryClient()} />);

    expect(
      await screen.findByTestId('final-resolution-banner')
    ).toHaveTextContent(/Verified Recovery/i);
    expect(
      await screen.findByTestId('verification-verdict-banner')
    ).toHaveTextContent(/Verdict: RECOVERED/i);
  });
});
