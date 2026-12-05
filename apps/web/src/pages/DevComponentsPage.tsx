import React, { useState } from 'react';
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
  ToastMessage,
  ToastRegion,
  UntrustedText,
} from '../components';

interface SampleRow {
  id: string;
  service: string;
  status: string;
}

const SAMPLE_ROWS: SampleRow[] = [
  { id: 'run_01', service: 'orders', status: 'needs_review' },
  { id: 'run_02', service: 'inventory', status: 'completed' },
];

/**
 * Dev-only visual showcase of every shared component in every state.
 * Gated behind import.meta.env.DEV in App.tsx.
 */
export const DevComponentsPage: React.FC = () => {
  const [dialogOpen, setDialogOpen] = useState(false);
  const [selectedRow, setSelectedRow] = useState<string | null>(null);
  const [toasts, setToasts] = useState<ToastMessage[]>([
    { id: 't1', kind: 'info', text: 'Info toast notification' },
    { id: 't2', kind: 'success', text: 'Plan approved successfully' },
    { id: 't3', kind: 'error', text: 'Target state unavailable (503)' },
  ]);

  const futureExpiry = new Date(Date.now() + 9 * 60 * 1000).toISOString();
  const pastExpiry = new Date(Date.now() - 10 * 1000).toISOString();

  return (
    <div className="stack-md">
      <h1 style={{ margin: 0 }}>OpsPilot Component Library (/dev/components)</h1>

      <Section title="Buttons">
        <div className="row-wrap">
          <Button variant="primary">Primary</Button>
          <Button variant="secondary">Secondary</Button>
          <Button variant="danger">Danger</Button>
          <Button variant="ghost">Ghost</Button>
          <Button variant="primary" loading>
            Loading
          </Button>
          <Button
            variant="primary"
            disabled
            disabledReason="Run is not in needs_review"
          >
            Disabled with Reason
          </Button>
        </div>
      </Section>

      <Section title="StatusBadge & ResolutionBadge">
        <div className="row-wrap">
          <StatusBadge status="queued" />
          <StatusBadge status="investigating" />
          <StatusBadge status="needs_review" />
          <StatusBadge status="approved" />
          <StatusBadge status="executing" />
          <StatusBadge status="verifying" />
          <StatusBadge status="completed" resolution="verified_recovery" />
          <StatusBadge status="completed" resolution="false_alarm_closed" />
          <StatusBadge status="escalated" errorCode="stale_target" />
          <StatusBadge status="failed" errorCode="execution_uncertain" />
        </div>
        <div className="row-wrap">
          <ResolutionBadge resolution="verified_recovery" />
          <ResolutionBadge resolution="false_alarm_closed" />
          <ResolutionBadge resolution="escalated" reason="reviewer_rejected" />
          <ResolutionBadge resolution="failed" reason="run_timeout" />
        </div>
      </Section>

      <Section title="Stepper">
        <Stepper status="needs_review" />
        <Stepper status="completed" resolution="verified_recovery" />
        <Stepper status="escalated" errorCode="approval_expired" />
      </Section>

      <Section title="Card & KeyValueList">
        <Card>
          <KeyValueList
            items={[
              { key: 'Action', value: 'rollback_service', mono: true },
              { key: 'Target', value: 'orders (lab-orders)', mono: true },
              { key: 'Version', value: 'v1.1.0 → v1.0.0', mono: true },
            ]}
          />
        </Card>
      </Section>

      <Section title="Sortable & Keyboard-Focusable Table">
        <Table
          caption="Sample runs"
          rows={SAMPLE_ROWS}
          rowKey={(r) => r.id}
          onRowActivate={(r) => setSelectedRow(r.id)}
          columns={[
            {
              key: 'id',
              header: 'Run ID',
              sortValue: (r) => r.id,
              render: (r) => <span className="mono">{r.id}</span>,
            },
            {
              key: 'service',
              header: 'Service',
              sortValue: (r) => r.service,
              render: (r) => r.service,
            },
            {
              key: 'status',
              header: 'Status',
              render: (r) => <StatusBadge status={r.status} />,
            },
          ]}
        />
        {selectedRow && (
          <p style={{ margin: 0 }}>Activated row: {selectedRow}</p>
        )}
      </Section>

      <Section title="CopyableHash & Countdown">
        <div className="row-wrap">
          <CopyableHash hash={'a3f19c8b2e01'.repeat(5) + 'abcd'} label="Plan Hash" />
          <span>Active:</span>
          <Countdown expiresAt={futureExpiry} />
          <span>Expired:</span>
          <Countdown expiresAt={pastExpiry} />
        </div>
      </Section>

      <Section title="UntrustedText">
        <UntrustedText
          origin="model text"
          text={'<script>alert(1)</script> [link](https://evil.test) ' + 'A'.repeat(240)}
          maxChars={120}
        />
      </Section>

      <Section title="EmptyState, ErrorState, Skeleton & Dialog">
        <EmptyState
          title="No runs found"
          description="Try clearing your status filter."
        />
        <ErrorState
          message="503 target_state_unavailable"
          onRetry={() => undefined}
        />
        <Skeleton lines={3} />
        <div>
          <Button variant="primary" onClick={() => setDialogOpen(true)}>
            Open Sample Dialog
          </Button>
        </div>
        <Dialog
          isOpen={dialogOpen}
          title="Sample Modal Dialog"
          onClose={() => setDialogOpen(false)}
          footer={
            <>
              <Button variant="secondary" onClick={() => setDialogOpen(false)}>
                Close
              </Button>
              <Button variant="primary" onClick={() => setDialogOpen(false)}>
                Confirm
              </Button>
            </>
          }
        >
          <p style={{ margin: 0 }}>
            Focus is trapped inside this dialog; Escape closes and returns focus.
          </p>
        </Dialog>
      </Section>

      <ToastRegion
        toasts={toasts}
        onDismiss={(id) =>
          setToasts((prev) => prev.filter((item) => item.id !== id))
        }
      />
    </div>
  );
};
