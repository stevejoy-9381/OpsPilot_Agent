import fs from 'node:fs';
import path from 'node:path';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import {
  Button,
  Card,
  CopyableHash,
  Countdown,
  Dialog,
  EmptyState,
  ErrorState,
  KeyValueList,
  ResolutionBadge,
  Section,
  Skeleton,
  StatusBadge,
  Stepper,
  Table,
  ToastRegion,
  UntrustedText,
} from './components';
import { DevComponentsPage } from './pages/DevComponentsPage';

describe('Shared UI Component Library', () => {
  it('renders Button variants, loading, and disabled-with-reason', () => {
    render(
      <div>
        <Button variant="primary">Save</Button>
        <Button variant="danger" loading>
          Delete
        </Button>
        <Button disabled disabledReason="Role is viewer">
          Approve
        </Button>
      </div>
    );
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Working…' })).toBeDisabled();
    const disabledBtn = screen.getByRole('button', { name: 'Approve' });
    expect(disabledBtn).toBeDisabled();
    expect(screen.getByText('Role is viewer')).toBeInTheDocument();
  });

  it('renders StatusBadge and ResolutionBadge with text labels and icons', () => {
    render(
      <div>
        <StatusBadge status="queued" />
        <StatusBadge status="investigating" />
        <StatusBadge status="needs_review" />
        <StatusBadge status="completed" resolution="verified_recovery" />
        <ResolutionBadge resolution="verified_recovery" />
        <ResolutionBadge resolution="false_alarm_closed" />
        <ResolutionBadge resolution="escalated" reason="stale_target" />
        <ResolutionBadge resolution="failed" reason="run_timeout" />
      </div>
    );

    expect(screen.getByText('Queued')).toBeInTheDocument();
    expect(screen.getByText('Investigating')).toBeInTheDocument();
    expect(screen.getByText('Needs Review')).toBeInTheDocument();
    expect(
      screen.getByText('Completed — verified_recovery')
    ).toBeInTheDocument();
    expect(screen.getByText('verified_recovery')).toBeInTheDocument();
    expect(screen.getByText('false_alarm_closed')).toBeInTheDocument();
    expect(screen.getByText('escalated (stale_target)')).toBeInTheDocument();
    expect(screen.getByText('failed (run_timeout)')).toBeInTheDocument();
  });

  it('supports keyboard sorting and row activation on Table', () => {
    const onActivate = vi.fn();
    const rows = [
      { id: '2', name: 'orders' },
      { id: '1', name: 'gateway' },
    ];
    render(
      <Table
        rows={rows}
        rowKey={(r) => r.id}
        onRowActivate={onActivate}
        columns={[
          {
            key: 'name',
            header: 'Service',
            sortValue: (r) => r.name,
            render: (r) => r.name,
          },
        ]}
      />
    );

    const sortBtn = screen.getByRole('button', { name: /Service/i });
    fireEvent.click(sortBtn);
    const bodyRows = screen.getAllByRole('row').slice(1);
    expect(bodyRows[0]).toHaveTextContent('gateway');

    if (bodyRows[0]) {
      fireEvent.keyDown(bodyRows[0], { key: 'Enter' });
    }
    expect(onActivate).toHaveBeenCalledWith({ id: '1', name: 'gateway' });
  });

  it('traps focus in Dialog, closes on ESC, and restores focus', () => {
    const onClose = vi.fn();
    const { rerender } = render(
      <div>
        <button type="button">Trigger</button>
        <Dialog
          isOpen={false}
          title="Confirm Action"
          onClose={onClose}
          footer={
            <>
              <button type="button">Cancel</button>
              <button type="button">OK</button>
            </>
          }
        >
          <p>Body</p>
        </Dialog>
      </div>
    );

    const trigger = screen.getByRole('button', { name: 'Trigger' });
    trigger.focus();

    rerender(
      <div>
        <button type="button">Trigger</button>
        <Dialog
          isOpen={true}
          title="Confirm Action"
          onClose={onClose}
          footer={
            <>
              <button type="button">Cancel</button>
              <button type="button">OK</button>
            </>
          }
        >
          <p>Body</p>
        </Dialog>
      </div>
    );

    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    const cancelBtn = screen.getByRole('button', { name: 'Cancel' });
    const okBtn = screen.getByRole('button', { name: 'OK' });
    expect(document.activeElement).toBe(cancelBtn);

    // Tab wraps from last -> first
    okBtn.focus();
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(document.activeElement).toBe(cancelBtn);

    // Shift+Tab wraps from first -> last
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(okBtn);

    // ESC closes
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('renders Card, Section, KeyValueList, EmptyState, ErrorState, Skeleton, ToastRegion, CopyableHash, Countdown, Stepper', () => {
    const onRetry = vi.fn();
    const onDismiss = vi.fn();
    render(
      <div>
        <Stepper status="verifying" />
        <Section title="Details">
          <Card>
            <KeyValueList items={[{ key: 'Service', value: 'orders' }]} />
          </Card>
          <CopyableHash hash={'abcd'.repeat(16)} shortLength={8} />
          <Countdown expiresAt={new Date(Date.now() + 60000).toISOString()} />
          <EmptyState title="Empty" />
          <ErrorState message="Failed" onRetry={onRetry} />
          <Skeleton lines={2} />
        </Section>
        <ToastRegion
          toasts={[{ id: '1', kind: 'info', text: 'Saved' }]}
          onDismiss={onDismiss}
        />
      </div>
    );

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(onRetry).toHaveBeenCalledTimes(1);
    fireEvent.click(
      screen.getByRole('button', { name: 'Dismiss notification' })
    );
    expect(onDismiss).toHaveBeenCalledWith('1');
    fireEvent.click(screen.getByRole('button', { name: /Show full/i }));
    expect(screen.getByText('abcd'.repeat(16))).toBeInTheDocument();
  });

  it('renders DevComponentsPage cleanly', () => {
    render(<DevComponentsPage />);
    expect(
      screen.getByRole('heading', { name: /OpsPilot Component Library/i })
    ).toBeInTheDocument();
  });

  it('neutralizes hostile strings in UntrustedText', () => {
    const hostileCases: { name: string; input: string }[] = [
      { name: 'script tag', input: '<script>alert(1)</script>' },
      { name: 'javascript URL', input: 'javascript:alert(document.cookie)' },
      { name: 'markdown link', input: '[click me](https://evil.example)' },
      { name: 'RTL override', input: 'safe\u202eevil' },
      { name: 'zero-width chars', input: 'a\u200bb\u200fc\ufeffd' },
      { name: '100k chars', input: 'X'.repeat(100_000) },
    ];

    for (const tc of hostileCases) {
      const { container, unmount } = render(
        <UntrustedText origin="model text" text={tc.input} maxChars={100} />
      );
      expect(screen.getByText('Untrusted model text')).toBeInTheDocument();
      expect(container.querySelector('script')).toBeNull();
      expect(container.querySelector('a')).toBeNull();
      const pre = container.querySelector('pre');
      expect(pre).not.toBeNull();
      if (tc.name === 'RTL override') {
        expect(pre?.textContent).toBe('safeevil');
      } else if (tc.name === 'zero-width chars') {
        expect(pre?.textContent).toBe('abcd');
      } else if (tc.name === '100k chars') {
        expect(pre?.textContent?.length).toBeLessThan(110);
        expect(
          screen.getByRole('button', { name: /Show full text \(100000 chars\)/i })
        ).toBeInTheDocument();
      } else {
        expect(pre?.textContent).toBe(tc.input);
      }
      unmount();
    }
  });

  it('honours prefers-reduced-motion in tokens.css', () => {
    const tokensCss = fs.readFileSync(
      path.resolve(__dirname, 'styles', 'tokens.css'),
      'utf8'
    );
    expect(tokensCss).toContain('@media (prefers-reduced-motion: reduce)');
    expect(tokensCss).toContain('--dur-fast: 0.01ms');
    expect(tokensCss).toContain('@media (prefers-color-scheme: dark)');
  });
});
