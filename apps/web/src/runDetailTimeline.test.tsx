import { act, render, screen, waitFor } from '@testing-library/react';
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
import { computeBackoffSeconds } from './hooks/useRunEvents';

const RUN_ID = '11111111-1111-4111-8111-111111111111';
const TENANT_ID = '33333333-3333-4333-8333-333333333333';
const USER_ID = '44444444-4444-4444-8444-444444444444';

class MockEventSource {
  static instances: MockEventSource[] = [];
  url: string;
  withCredentials: boolean;
  onopen: (() => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  listeners: Record<string, ((ev: MessageEvent) => void)[]> = {};
  closed = false;

  constructor(url: string, opts?: EventSourceInit) {
    this.url = url;
    this.withCredentials = Boolean(opts?.withCredentials);
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, cb: (ev: MessageEvent) => void) {
    this.listeners[type] = this.listeners[type] ?? [];
    this.listeners[type]!.push(cb);
  }

  close() {
    this.closed = true;
  }

  emitOpen() {
    this.onopen?.();
  }

  emitEvent(type: string, data: unknown) {
    const ev = new MessageEvent(type, { data: JSON.stringify(data) });
    for (const cb of this.listeners[type] ?? []) {
      cb(ev);
    }
    if (type === 'message' || !(type in this.listeners)) {
      this.onmessage?.(ev);
    }
  }

  emitError() {
    this.onerror?.();
  }
}

function makeRun(status = 'investigating', version = 2) {
  return {
    id: RUN_ID,
    tenant_id: TENANT_ID,
    incident_id: '55555555-5555-4555-8555-555555555555',
    case_id: 'S1',
    status,
    resolution: status === 'completed' ? 'verified_recovery' : null,
    version,
    remaining_calls: 6,
    max_calls: 8,
    last_error: null,
    evidence_ids: [],
    hypotheses: [],
    proposed_plan_id: null,
    diagnosis: {
      id: '99999999-9999-4999-8999-999999999999',
      root_cause_service: 'orders',
      root_cause_category: 'bad_deploy',
      mechanism: 'connection_pool_exhaustion',
      evidence_ids: [],
      confidence: 0.9,
      outcome_kind: 'diagnosed',
      outcome_reason: 'concluded_by_model',
      gate_rejection_count: 0,
      created_at: '2026-11-25T16:00:00Z',
    },
    ledger_summary: null,
    gate_rejection_count: 0,
    execution: null,
    created_at: '2026-11-25T16:00:00Z',
    updated_at: '2026-11-25T16:01:00Z',
    finished_at: null,
  };
}

function makeEvent(seq: number, type: string, payload: Record<string, unknown> = {}) {
  return {
    id: seq,
    run_id: RUN_ID,
    tenant_id: TENANT_ID,
    seq,
    type,
    actor: 'agent',
    payload,
    created_at: `2026-11-25T16:00:0${seq}Z`,
    source: 'run',
    execution_id: null,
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
  http.get(`/runs/${RUN_ID}`, () => HttpResponse.json(makeRun())),
  http.get(`/runs/${RUN_ID}/evidence`, () => HttpResponse.json([])),
  http.get(`/runs/${RUN_ID}/verification`, () =>
    HttpResponse.json({ detail: 'not found' }, { status: 404 })
  ),
  http.get(`/runs/${RUN_ID}/events`, () =>
    HttpResponse.json({
      items: [makeEvent(1, 'run_created', { max_calls: 8 })],
      last_seq: 1,
      has_more: false,
    })
  )
);

beforeAll(() => {
  server.listen({ onUnhandledRequest: 'error' });
  vi.stubGlobal('EventSource', MockEventSource);
});

afterEach(() => {
  server.resetHandlers();
  MockEventSource.instances = [];
  vi.useRealTimers();
  window.history.pushState({}, '', '/');
});

afterAll(() => {
  vi.unstubAllGlobals();
  server.close();
});

describe('Run Detail Shell & Live Timeline', () => {
  it('supports deep links to tabs and renders 404 for cross-tenant/missing runs', async () => {
    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=hypotheses`);
    const { unmount } = render(<App queryClient={createAppQueryClient()} />);

    expect(
      await screen.findByRole('heading', { name: /Hypotheses \(0\)/i })
    ).toBeInTheDocument();
    unmount();

    // 404 isolation
    server.use(
      http.get(`/runs/missing-id`, () =>
        HttpResponse.json({ detail: 'Not found' }, { status: 404 })
      ),
      http.get(`/runs/missing-id/evidence`, () => HttpResponse.json([])),
      http.get(`/runs/missing-id/events`, () =>
        HttpResponse.json({ detail: 'Not found' }, { status: 404 })
      )
    );
    window.history.pushState({}, '', '/runs/missing-id');
    render(<App queryClient={createAppQueryClient()} />);
    expect(
      await screen.findByRole(
        'heading',
        { name: /404 — Resource Not Found/i },
        { timeout: 3000 }
      )
    ).toBeInTheDocument();
  });

  it('delivers SSE events in order, deduplicates, handles unknown event types, and refetches on state change', async () => {
    let runFetches = 0;
    let currentStatus = 'investigating';
    let currentVersion = 2;

    server.use(
      http.get(`/runs/${RUN_ID}`, () => {
        runFetches += 1;
        return HttpResponse.json(makeRun(currentStatus, currentVersion));
      })
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=timeline`);
    render(<App queryClient={createAppQueryClient()} />);

    expect(await screen.findByText('Run Created')).toBeInTheDocument();
    const es = MockEventSource.instances[0];
    expect(es).toBeDefined();
    expect(es?.withCredentials).toBe(true);

    act(() => {
      es?.emitOpen();
    });
    expect(screen.getByTestId('live-connection-indicator')).toHaveTextContent(
      'Live (SSE)'
    );

    const initialFetches = runFetches;
    currentStatus = 'completed';
    currentVersion = 5;

    act(() => {
      // Unknown event type (arrives on generic message stream)
      es?.emitEvent('message', makeEvent(2, 'custom_probe_ping', { tool: 'ping' }));
      // Duplicate seq=1 should be ignored
      es?.emitEvent('run_created', makeEvent(1, 'run_created', { max_calls: 8 }));
      // State-changing event triggers run refetch and terminal stream close
      es?.emitEvent(
        'verification_completed',
        makeEvent(3, 'verification_completed', { verdict: 'recovered' })
      );
    });

    expect(
      await screen.findByText('Event: custom_probe_ping')
    ).toBeInTheDocument();
    expect(screen.getByText('Verification Completed')).toBeInTheDocument();
    expect(screen.getAllByText('Run Created')).toHaveLength(1);

    await waitFor(() => expect(runFetches).toBeGreaterThan(initialFetches));
    expect(
      await screen.findByTestId('live-connection-indicator')
    ).toHaveTextContent('Stream closed (terminal status)');
  });

  it('computes exponential backoff with jitter and falls back to polling after 3 SSE failures', async () => {
    expect(computeBackoffSeconds(1, 0.5)).toBe(1);
    expect(computeBackoffSeconds(2, 0.5)).toBe(2);
    expect(computeBackoffSeconds(3, 0.5)).toBe(4);
    expect(computeBackoffSeconds(10, 0.5)).toBe(30);

    vi.useFakeTimers({ shouldAdvanceTime: true });
    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=timeline`);
    render(<App queryClient={createAppQueryClient()} />);

    await screen.findByText('Run Created');

    // Failure 1 -> reconnecting
    act(() => {
      MockEventSource.instances[0]?.emitError();
    });
    expect(screen.getByTestId('live-connection-indicator')).toHaveTextContent(
      /Reconnecting in/i
    );

    // Advance past backoff to open 2nd EventSource, fail it
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    act(() => {
      MockEventSource.instances[1]?.emitError();
    });

    // Advance past backoff to open 3rd EventSource, fail it -> polling fallback
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    act(() => {
      MockEventSource.instances[2]?.emitError();
    });

    expect(screen.getByTestId('live-connection-indicator')).toHaveTextContent(
      'Polling (3s fallback)'
    );
  });

  it('disconnects, resumes with after_seq, detects gaps, and recovers without duplicates', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const seenAfterSeqs: string[] = [];

    server.use(
      http.get(`/runs/${RUN_ID}/events`, ({ request }) => {
        const afterSeq = new URL(request.url).searchParams.get('after_seq') ?? '0';
        seenAfterSeqs.push(afterSeq);
        if (afterSeq === '1') {
          return HttpResponse.json({
            items: [
              makeEvent(2, 'tool_dispatched', { tool: 'search_logs' }),
              makeEvent(3, 'observation_created', { evidence_id: 'ev_01' }),
            ],
            last_seq: 3,
            has_more: false,
          });
        }
        return HttpResponse.json({
          items: [makeEvent(1, 'run_created', { max_calls: 8 })],
          last_seq: 1,
          has_more: false,
        });
      })
    );

    window.history.pushState({}, '', `/runs/${RUN_ID}?tab=timeline`);
    render(<App queryClient={createAppQueryClient()} />);

    expect(await screen.findByText('Run Created')).toBeInTheDocument();

    // Force SSE disconnect on seq=1
    act(() => {
      MockEventSource.instances[0]?.emitError();
    });
    expect(screen.getByTestId('live-connection-indicator')).toHaveTextContent(
      /Reconnecting in/i
    );

    // Advance past backoff -> 2nd EventSource opens with after_seq=1
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    const es2 = MockEventSource.instances[1];
    expect(es2?.url).toContain('after_seq=1');
    act(() => {
      es2?.emitOpen();
      // Server emits seq=3 (skipping seq=2) -> triggers gap catch-up refetch
      es2?.emitEvent(
        'observation_created',
        makeEvent(3, 'observation_created', { evidence_id: 'ev_01' })
      );
    });

    expect(await screen.findByText('Tool Dispatched')).toBeInTheDocument();
    expect(screen.getByText('Observation Recorded')).toBeInTheDocument();
    expect(screen.getAllByText('Observation Recorded')).toHaveLength(1);
    expect(seenAfterSeqs).toContain('1');
  });
});
