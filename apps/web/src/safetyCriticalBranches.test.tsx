import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ApiError } from './api/client';
import { mapDecisionError } from './api/errors';
import { DecisionConfirmDialog } from './components/DecisionConfirmDialog';
import { UntrustedText } from './components/UntrustedText';

describe('100% branch coverage for safety-critical modules', () => {
  it('covers all branches of UntrustedText', () => {
    // Neither origin nor label, empty text -> falls back to default origin & emptyText
    const { rerender } = render(<UntrustedText text={null} />);
    expect(screen.getByText('Untrusted model text')).toBeInTheDocument();
    expect(screen.getByText('(none)')).toBeInTheDocument();

    // Long text -> expand and collapse
    rerender(
      <UntrustedText label="operator input" text={'A'.repeat(25)} cap={10} />
    );
    expect(screen.getByText('Untrusted operator input')).toBeInTheDocument();
    const toggle = screen.getByRole('button', { name: /Show full text/i });
    fireEvent.click(toggle);
    expect(screen.getByText('A'.repeat(25))).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Show less/i }));
    expect(screen.getByText('AAAAAAAAAA...')).toBeInTheDocument();
  });

  it('covers all branches of mapDecisionError', () => {
    // Non-ApiError
    expect(mapDecisionError(new Error('boom')).code).toBe('network_error');

    // ApiError without details for concurrent_modification, stale_target, rate_limited
    expect(
      mapDecisionError(
        new ApiError(409, 'Conflict', {
          detail: 'c',
          error: { code: 'concurrent_modification', message: 'c', details: {} },
        })
      ).message
    ).toContain('expected version ?, current ?');

    expect(
      mapDecisionError(
        new ApiError(409, 'Conflict', {
          detail: 's',
          error: { code: 'stale_target', message: 's', details: {} },
        })
      ).message
    ).toContain('from ? to ?');

    expect(
      mapDecisionError(
        new ApiError(429, 'Too Many', {
          detail: 'r',
          error: { code: 'rate_limited', message: 'r', details: {} },
        })
      ).message
    ).toContain('wait a moment');

    expect(
      mapDecisionError(
        new ApiError(403, 'Forbidden', {
          detail: 'sod',
          error: {
            code: 'separation_of_duties_violation',
            message: 'sod',
            details: {},
          },
        })
      ).code
    ).toBe('separation_of_duties_violation');

    expect(
      mapDecisionError(
        new ApiError(403, 'Forbidden', {
          detail: 'csrf',
          error: { code: 'csrf_failed', message: 'csrf', details: {} },
        })
      ).code
    ).toBe('csrf_failed');

    expect(
      mapDecisionError(
        new ApiError(401, 'Unauthorized', {
          detail: 'u',
          error: { code: 'unauthorized', message: 'u', details: {} },
        })
      ).code
    ).toBe('unauthorized');

    const unknownWithMsg = mapDecisionError(
      new ApiError(500, 'Err', {
        detail: 'weird',
        error: { code: 'weird', message: 'weird', details: {} },
      })
    );
    expect(unknownWithMsg.message).toBe('weird');

    const unknownEmpty = mapDecisionError(
      new ApiError(500, 'Err', {
        detail: '',
        error: { code: 'weird', message: '', details: {} },
      })
    );
    expect(unknownEmpty.message).toBe('An unexpected error occurred.');
  });

  it('covers all branches of DecisionConfirmDialog', () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    render(
      <DecisionConfirmDialog
        isOpen={true}
        decision="reject"
        action="restart_service"
        service={null}
        targetId={null}
        currentVersion={null}
        targetVersion={null}
        planHash={'a'.repeat(64)}
        expiresAt="2026-11-27T18:00:00Z"
        reason="Still broken"
        isSubmitting={false}
        onConfirm={onConfirm}
        onCancel={onCancel}
      />
    );

    const cancelBtn = screen.getByRole('button', { name: 'Cancel' });
    const confirmBtn = screen.getByRole('button', { name: 'Confirm Reject' });
    expect(document.activeElement).toBe(cancelBtn);

    // Shift+Tab wraps from first -> last
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(confirmBtn);

    // Tab wraps from last -> first
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(document.activeElement).toBe(cancelBtn);

    // Escape calls onCancel
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onCancel).toHaveBeenCalledTimes(1);

    // Non-edge Tab / submitting state (all buttons disabled -> focusables.length === 0)
    render(
      <DecisionConfirmDialog
        isOpen={true}
        decision="approve"
        action="rollback_service"
        service="orders"
        targetId="lab-orders"
        currentVersion="v1.1.0"
        targetVersion="v1.0.0"
        planHash={'a'.repeat(64)}
        expiresAt="2026-11-27T18:00:00Z"
        reason=""
        isSubmitting={true}
        onConfirm={onConfirm}
        onCancel={onCancel}
      />
    );
    fireEvent.keyDown(document, { key: 'Tab' });
    fireEvent.keyDown(document, { key: 'Escape' });
  });
});
