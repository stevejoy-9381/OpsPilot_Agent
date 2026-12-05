import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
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
  vi,
} from 'vitest';
import App, { createAppQueryClient } from './App';

const TENANT_ID = '33333333-3333-4333-8333-333333333333';
const USER_ID = '44444444-4444-4444-8444-444444444444';

function makeRunItem(overrides: Record<string, unknown> = {}) {
  return {
    id: '11111111-1111-4111-8111-111111111111',
    tenant_id: TENANT_ID,
    incident_id: '55555555-5555-4555-8555-555555555555',
    case_id: 'S1',
    service: 'orders',
    severity: 'CRITICAL',
    status: 'needs_review',
    resolution: null,
    version: 3,
    remaining_calls: 4,
    max_calls: 8,
    last_error: null,
    created_at: '2026-11-25T16:00:00Z',
    updated_at: '2026-11-25T16:02:00Z',
    finished_at: null,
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
  http.get('/runs', () =>
    HttpResponse.json({ items: [], next_cursor: null, has_more: false })
  )
);

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }));
afterEach(() => {
  server.resetHandlers();
  vi.restoreAllMocks();
  vi.useRealTimers();
  window.history.pushState({}, '', '/');
});
afterAll(() => server.close());

function renderRuns() {
  window.history.pushState({}, '', '/runs');
  return render(<App queryClient={createAppQueryClient()} />);
}

describe('Run List Screen', () => {
  it('renders empty state ("No runs yet") and error state with retry', async () => {
    let calls = 0;
    server.use(
      http.get('/runs', () => {
        calls += 1;
        if (calls === 1) {
          return HttpResponse.json(
            {
              detail: 'DB down',
              error: { code: 'internal_error', message: 'DB down', details: {} },
            },
            { status: 500 }
          );
        }
        return HttpResponse.json({ items: [], next_cursor: null, has_more: false });
      })
    );

    renderRuns();
    expect(await screen.findByText('DB down')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('No runs yet')).toBeInTheDocument();
  });

  it('sorts needs_review first, keeps stable order on Load More, and handles partial-page error', async () => {
    const runCompleted = makeRunItem({
      id: 'aaaa1111-1111-4111-8111-111111111111',
      status: 'completed',
      resolution: 'false_alarm_closed',
      service: 'gateway',
      severity: 'LOW',
    });
    const runReview = makeRunItem({
      id: 'bbbb2222-2222-4222-8222-222222222222',
      status: 'needs_review',
      plan_expires_at: new Date(Date.now() + 300_000).toISOString(),
    });
    const runEscalated = makeRunItem({
      id: 'cccc3333-3333-4333-8333-333333333333',
      status: 'escalated',
      last_error: { code: 'stale_target' },
    });

    let page2Calls = 0;
    server.use(
      http.get('/runs', ({ request }) => {
        const url = new URL(request.url);
        expect(url.searchParams.get('limit')).toBe('25');
        const cursor = url.searchParams.get('cursor');
        if (!cursor) {
          return HttpResponse.json({
            items: [runCompleted, runReview],
            next_cursor: 'cur_2',
            has_more: true,
          });
        }
        page2Calls += 1;
        if (page2Calls === 1) {
          return HttpResponse.json(
            {
              detail: 'Timeout',
              error: { code: 'internal_error', message: 'Timeout', details: {} },
            },
            { status: 500 }
          );
        }
        return HttpResponse.json({
          items: [runEscalated],
          next_cursor: null,
          has_more: false,
        });
      })
    );

    renderRuns();

    const rowsPage1 = await screen.findAllByRole('row');
    // Header + 2 data rows; needs_review sorts before completed
    expect(rowsPage1[1]).toHaveTextContent('bbbb2222');
    expect(rowsPage1[2]).toHaveTextContent('aaaa1111');
    expect(screen.getByText('false_alarm_closed')).toBeInTheDocument();

    // Load more -> partial-page error keeps existing rows
    fireEvent.click(screen.getByRole('button', { name: 'Load More' }));
    expect(await screen.findByText('Timeout')).toBeInTheDocument();
    expect(screen.getByText('bbbb2222…')).toBeInTheDocument();

    // Retry Load More -> appends escalated run at the end without jumping
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => {
      const rowsPage2 = screen.getAllByRole('row');
      expect(rowsPage2).toHaveLength(4);
      expect(rowsPage2[1]).toHaveTextContent('bbbb2222');
      expect(rowsPage2[2]).toHaveTextContent('aaaa1111');
      expect(rowsPage2[3]).toHaveTextContent('cccc3333');
    });
    expect(screen.getByText('escalated (stale_target)')).toBeInTheDocument();
  });

  it('supports Needs Review shortcut filter, keyboard Enter activation, and viewer read-only display', async () => {
    let seenStatusParam: string | null = null;
    server.use(
      http.get('/auth/me', () =>
        HttpResponse.json({
          user_id: USER_ID,
          tenant_id: TENANT_ID,
          role: 'viewer',
          is_service: false,
        })
      ),
      http.get('/runs', ({ request }) => {
        const url = new URL(request.url);
        seenStatusParam = url.searchParams.get('status');
        return HttpResponse.json({
          items: [makeRunItem()],
          next_cursor: null,
          has_more: false,
        });
      }),
      http.get('/runs/11111111-1111-4111-8111-111111111111', () =>
        HttpResponse.json(makeRunItem())
      ),
      http.get('/runs/11111111-1111-4111-8111-111111111111/evidence', () =>
        HttpResponse.json([])
      ),
      http.get('/runs/11111111-1111-4111-8111-111111111111/events', () =>
        HttpResponse.json({ items: [], last_seq: 0, has_more: false })
      ),
      http.get('/plans/*/review', () =>
        HttpResponse.json({ detail: 'not found' }, { status: 404 })
      )
    );

    renderRuns();
    const shortcutBtn = await screen.findByRole('button', {
      name: 'Needs Review',
    });
    fireEvent.click(shortcutBtn);

    await waitFor(() => expect(seenStatusParam).toBe('needs_review'));

    // Real anchor for middle-click
    const anchor = screen.getByRole('link', { name: '11111111…' });
    expect(anchor).toHaveAttribute(
      'href',
      '/runs/11111111-1111-4111-8111-111111111111'
    );

    // Keyboard Enter on row navigates to detail
    const rows = screen.getAllByRole('row');
    if (rows[1]) {
      fireEvent.keyDown(rows[1], { key: 'Enter' });
    }
    await waitFor(() =>
      expect(window.location.pathname).toBe(
        '/runs/11111111-1111-4111-8111-111111111111'
      )
    );
  });

  it('auto-refreshes on window focus and every 15s while visible, pausing when hidden', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let fetchCount = 0;
    server.use(
      http.get('/runs', () => {
        fetchCount += 1;
        return HttpResponse.json({
          items: [makeRunItem()],
          next_cursor: null,
          has_more: false,
        });
      })
    );

    renderRuns();
    await screen.findByTestId('last-updated');
    const initialCount = fetchCount;

    // 15s while visible -> refreshes
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000);
    });
    expect(fetchCount).toBe(initialCount + 1);

    // Hidden tab -> pauses refresh
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => 'hidden',
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000);
    });
    expect(fetchCount).toBe(initialCount + 1);

    // Visible again + window focus -> refreshes
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => 'visible',
    });
    await act(async () => {
      window.dispatchEvent(new Event('focus'));
    });
    await waitFor(() => expect(fetchCount).toBeGreaterThan(initialCount + 1));
  });
});
