import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { RunTraceAndCostTab } from './pages/RunTraceAndCostTab';
import type { LLMCallSummaryView, RunCostView, TraceSpanView } from './api/types';

vi.mock('./auth/AuthContext', () => ({
  useAuth: () => ({
    user: { id: 'usr_1', email: 'admin@example.com', role: 'admin', tenant_id: 't1' },
  }),
}));

function renderWithQuery(ui: React.ReactElement) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe('RunTraceAndCostTab', () => {
  it('renders partial/incomplete cost data without NaN and shows invoice disclaimer', () => {
    const partialCost: RunCostView = {
      run_id: 'run-1',
      eval_batch_id: null,
      computed_at: '2026-12-01T12:00:00Z',
      price_table_version: 'v1:dbf42493b8c8da60',
      checked_on: '2026-12-01',
      billed_cost_usd: null,
      notional_cost_usd: null,
      wasted_cost_usd: '0.00010000',
      input_tokens: 500,
      output_tokens: 0,
      thinking_tokens: 0,
      llm_calls: 1,
      provider_errors: 1,
      node_latency_p50_ms: {},
      node_latency_p95_ms: {},
      total_wall_ms: 120,
      tool_calls: 0,
      verifier_ms: null,
      usage_incomplete: true,
      cost_basis_note: 'estimate from token usage x price table; not a provider invoice',
    };

    const { container } = renderWithQuery(
      <RunTraceAndCostTab
        runId="run-1"
        initialTrace={{ trace_id: 'a'.repeat(32), spans: [] }}
        initialCalls={[]}
        initialCost={partialCost}
      />
    );

    expect(container.textContent).not.toContain('NaN');
    expect(screen.getByText(/Usage incomplete/i)).toBeInTheDocument();
    expect(
      screen.getByText(/estimate from token usage x price table; not a provider invoice/i)
    ).toBeInTheDocument();
    expect(screen.getAllByText('N/A').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/v1:dbf42493b8c8da60 \(checked 2026-12-01\)/)).toBeInTheDocument();
  });

  it('renders waterfall with "worker restarted" gap marker on resumed runs', () => {
    const spans: TraceSpanView[] = [
      {
        trace_id: 'a'.repeat(32),
        span_id: '1'.repeat(16),
        parent_span_id: null,
        execution_id: null,
        kind: 'node',
        name: 'node.await_review',
        started_at: '2026-12-01T12:00:00.000Z',
        ended_at: '2026-12-01T12:00:00.100Z',
        duration_ms: 100,
        status: 'ok',
        error_code: null,
        attributes: { node: 'await_review' },
      },
      {
        trace_id: 'a'.repeat(32),
        span_id: '2'.repeat(16),
        parent_span_id: null,
        execution_id: null,
        kind: 'node',
        name: 'node.resume',
        started_at: '2026-12-01T12:00:05.000Z',
        ended_at: '2026-12-01T12:00:05.050Z',
        duration_ms: 50,
        status: 'ok',
        error_code: null,
        attributes: { node: 'resume', resumed: true },
      },
    ];

    const calls: LLMCallSummaryView[] = [
      {
        id: 'call-1',
        run_id: 'run-1',
        node: 'plan_step',
        step_index: 1,
        purpose: 'investigate',
        provider: 'google_genai',
        model: 'gemini-2.5-flash',
        model_version: null,
        prompt_version: 'v1',
        prompt_hash: 'b'.repeat(64),
        input_tokens: 400,
        output_tokens: 45,
        thinking_tokens: 0,
        cached_tokens: 0,
        latency_ms: 12.3,
        attempt: 1,
        finish_reason: 'STOP',
        error_type: null,
        request_id: null,
        started_at: '2026-12-01T12:00:00.010Z',
        ended_at: '2026-12-01T12:00:00.022Z',
        has_payload: true,
        purged_at: null,
      },
    ];

    renderWithQuery(
      <RunTraceAndCostTab
        runId="run-1"
        initialTrace={{ trace_id: 'a'.repeat(32), spans }}
        initialCalls={calls}
      />
    );

    expect(screen.getByText(/worker restarted/i)).toBeInTheDocument();
    expect(screen.getByText(/node\.await_review/)).toBeInTheDocument();
    expect(screen.getByText(/node\.resume/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /View payload/i })).toBeInTheDocument();
  });
});
