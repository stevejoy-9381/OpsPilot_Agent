import { fireEvent, render, screen, waitFor } from '@testing-library/react';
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
import { ApiError, apiFetch } from './api/client';
import { RequireRole, AuthProvider } from './auth/AuthContext';

const TENANT_ID = '33333333-3333-4333-8333-333333333333';
const USER_ID = '44444444-4444-4444-8444-444444444444';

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
    HttpResponse.json({ items: [], next_cursor: null, has_more: false })
  )
);

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }));
afterEach(() => {
  server.resetHandlers();
  vi.restoreAllMocks();
  window.history.pushState({}, '', '/');
});
afterAll(() => server.close());

function renderAt(path: string) {
  window.history.pushState({}, '', path);
  return render(<App queryClient={createAppQueryClient()} />);
}

describe('Foundation requirements', () => {
  it('handles login success (preserving returnTo) and login failure without writing to storage', async () => {
    const storageSpy = vi.spyOn(Storage.prototype, 'setItem');

    server.use(
      http.get('/auth/me', () =>
        HttpResponse.json({ detail: 'Not authenticated' }, { status: 401 })
      ),
      http.post('/auth/login', async ({ request }) => {
        const body = (await request.json()) as {
          email: string;
          password: string;
        };
        if (body.password !== 'correct-pass') {
          return HttpResponse.json(
            { detail: 'Invalid credentials' },
            { status: 401 }
          );
        }
        return HttpResponse.json({
          message: 'Login successful',
          csrf_token: 'csrf-123',
          user_id: USER_ID,
          tenant_id: TENANT_ID,
          role: 'reviewer',
        });
      })
    );

    renderAt('/runs');

    // Redirected to /login with returnTo=/runs
    const emailInput = await screen.findByLabelText(/Email/i);
    const passInput = screen.getByLabelText(/Password/i);

    fireEvent.change(emailInput, { target: { value: 'op@example.com' } });
    fireEvent.change(passInput, { target: { value: 'wrong-pass' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign In/i }));

    expect(await screen.findByText('Invalid credentials.')).toBeInTheDocument();

    fireEvent.change(passInput, { target: { value: 'correct-pass' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign In/i }));

    expect(
      await screen.findByRole('heading', { name: /Investigation Runs/i })
    ).toBeInTheDocument();
    expect(storageSpy).not.toHaveBeenCalled();
  });

  it('redirects to /login?reason=session_expired on 401 from API', async () => {
    server.use(
      http.get('/runs', () =>
        HttpResponse.json(
          {
            detail: 'Session expired',
            error: {
              code: 'unauthorized',
              message: 'Session expired',
              details: {},
            },
          },
          { status: 401 }
        )
      )
    );

    renderAt('/runs');

    expect(
      await screen.findByText(/Your session has expired or was revoked/i)
    ).toBeInTheDocument();
  });

  it('renders 404 for unknown routes', async () => {
    renderAt('/unknown/route');
    expect(
      await screen.findByRole('heading', { name: /404 — Resource Not Found/i })
    ).toBeInTheDocument();
  });

  it('hides RequireRole content for viewer and shows for reviewer', async () => {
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

    render(
      <AuthProvider>
        <RequireRole
          roles={['reviewer', 'admin']}
          fallback={<span>Read-only viewer</span>}
        >
          <button type="button">Approve Secret Action</button>
        </RequireRole>
      </AuthProvider>
    );

    expect(await screen.findByText('Read-only viewer')).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Approve Secret Action/i })
    ).toBeNull();
  });

  it('sends CSRF headers on POST and omits them on GET', async () => {
    document.cookie = 'csrftoken=tok-xyz';
    let getRequestedWith: string | null = 'unset';
    let postRequestedWith: string | null = null;
    let postCsrf: string | null = null;

    server.use(
      http.get('/test-get', ({ request }) => {
        getRequestedWith = request.headers.get('X-Requested-With');
        return HttpResponse.json({ ok: true });
      }),
      http.post('/test-post', ({ request }) => {
        postRequestedWith = request.headers.get('X-Requested-With');
        postCsrf = request.headers.get('X-CSRF-Token');
        return HttpResponse.json({ ok: true });
      })
    );

    await apiFetch('/test-get');
    await apiFetch('/test-post', { method: 'POST', body: JSON.stringify({}) });

    expect(getRequestedWith).toBeNull();
    expect(postRequestedWith).toBe('OpsPilotApp');
    expect(postCsrf).toBe('tok-xyz');
  });

  it('maps HTTP error statuses and network failures to ApiError', async () => {
    const statuses: [number, string, Record<string, string>?][] = [
      [400, 'bad_request'],
      [401, 'unauthorized'],
      [403, 'forbidden'],
      [404, 'not_found'],
      [409, 'stale_target'],
      [410, 'plan_expired'],
      [429, 'rate_limited', { 'Retry-After': '12' }],
      [503, 'target_state_unavailable'],
    ];

    for (const [status, code, headers] of statuses) {
      server.use(
        http.get('/err-test', () =>
          HttpResponse.json(
            {
              detail: `Err ${code}`,
              error: { code, message: `Message ${code}`, details: { status } },
            },
            { status, headers }
          )
        )
      );

      let caught: unknown;
      try {
        await apiFetch('/err-test', { skipAuthRedirect: true });
      } catch (e) {
        caught = e;
      }

      expect(caught).toBeInstanceOf(ApiError);
      const apiErr = caught as ApiError;
      expect(apiErr.status).toBe(status);
      expect(apiErr.code).toBe(code);
      if (status === 429) {
        expect(apiErr.details.retryAfter).toBe(12);
        expect(apiErr.message).toContain('12s');
      }
    }

    // Network failure -> ApiError with code network_error
    server.use(http.get('/net-fail', () => HttpResponse.error()));
    await waitFor(async () => {
      let netErr: unknown;
      try {
        await apiFetch('/net-fail');
      } catch (e) {
        netErr = e;
      }
      expect(netErr).toBeInstanceOf(ApiError);
      expect((netErr as ApiError).code).toBe('network_error');
    });
  });
});
