import { useCallback, useEffect, useRef, useState } from 'react';
import { buildApiUrl, getRunEvents } from '../api/client';
import type { RunEventResponse } from '../api/types';

export type LiveConnectionMode =
  | 'live'
  | 'reconnecting'
  | 'polling'
  | 'offline'
  | 'closed';

const TERMINAL_STATUSES = new Set(['completed', 'escalated', 'failed']);
const MAX_SSE_FAILURES = 3;

const SSE_EVENT_TYPES = [
  'run_created',
  'run_queued',
  'status_changed',
  'tool_dispatched',
  'observation_created',
  'gate_rejection_emitted',
  'plan_proposed',
  'plan_superseded',
  'approval_recorded',
  'approval_expired',
  'graph_resumed',
  'worker_claimed',
  'run_reclaimed',
  'worker_lease_lost',
  'execution_claimed',
  'execution_refused',
  'execution_dispatched',
  'execution_acknowledged',
  'execution_uncertain',
  'execution_reconciled',
  'execution_retried',
  'execution_failed',
  'verification_completed',
];

const STATE_CHANGING_EVENTS = new Set([
  'run_created',
  'run_queued',
  'status_changed',
  'plan_proposed',
  'plan_superseded',
  'approval_recorded',
  'approval_expired',
  'execution_claimed',
  'execution_refused',
  'execution_dispatched',
  'execution_acknowledged',
  'execution_uncertain',
  'execution_reconciled',
  'execution_failed',
  'verification_completed',
]);

function eventKey(ev: RunEventResponse): string {
  return `${ev.source ?? 'run'}:${ev.execution_id ?? ''}:${ev.seq}`;
}

export function computeBackoffSeconds(failureCount: number, jitterFactor = Math.random()): number {
  const baseMs = Math.min(30_000, 1000 * 2 ** Math.max(0, failureCount - 1));
  const jittered = baseMs * (0.8 + jitterFactor * 0.4);
  return Math.max(1, Math.round(jittered / 1000));
}

/**
 * Streams run timeline events via EventSource ({ withCredentials: true } so HttpOnly
 * session cookies are sent and Last-Event-ID is automatically sent on reconnect),
 * with exponential backoff + jitter, seq gap detection, and polling fallback.
 */
export function useRunEvents(
  runId: string,
  runStatus: string | undefined,
  onStateChanged: () => void
): {
  events: RunEventResponse[];
  mode: LiveConnectionMode;
  retryInSeconds: number | null;
  lastSeq: number;
  reconnect: () => void;
} {
  const [events, setEvents] = useState<RunEventResponse[]>([]);
  const [mode, setMode] = useState<LiveConnectionMode>('live');
  const [retryInSeconds, setRetryInSeconds] = useState<number | null>(null);
  const [lastSeq, setLastSeq] = useState(0);
  const [attemptEpoch, setAttemptEpoch] = useState(0);

  const eventMapRef = useRef<Map<string, RunEventResponse>>(new Map());
  const lastRunSeqRef = useRef<number>(0);
  const onStateChangedRef = useRef(onStateChanged);
  onStateChangedRef.current = onStateChanged;

  const mergeEvents = useCallback((incoming: RunEventResponse[]) => {
    if (incoming.length === 0) return { added: false, gapDetected: false, stateChanged: false };
    let added = false;
    let gapDetected = false;
    let stateChanged = false;

    for (const ev of incoming) {
      const isRunSource = (ev.source ?? 'run') === 'run';
      if (
        isRunSource &&
        lastRunSeqRef.current > 0 &&
        ev.seq > lastRunSeqRef.current + 1
      ) {
        gapDetected = true;
      }
      const key = eventKey(ev);
      if (!eventMapRef.current.has(key)) {
        eventMapRef.current.set(key, ev);
        added = true;
        if (STATE_CHANGING_EVENTS.has(ev.type)) {
          stateChanged = true;
        }
      }
      if (isRunSource && ev.seq > lastRunSeqRef.current) {
        lastRunSeqRef.current = ev.seq;
      }
    }

    if (added) {
      const sorted = Array.from(eventMapRef.current.values()).sort((a, b) => {
        if (a.seq !== b.seq && (a.source ?? 'run') === (b.source ?? 'run')) {
          return a.seq - b.seq;
        }
        if (a.created_at !== b.created_at) {
          return a.created_at < b.created_at ? -1 : 1;
        }
        return a.seq - b.seq;
      });
      setEvents(sorted);
      setLastSeq(lastRunSeqRef.current);
    }

    return { added, gapDetected, stateChanged };
  }, []);

  const reconnect = useCallback(() => {
    setMode('live');
    setRetryInSeconds(null);
    setAttemptEpoch((n) => n + 1);
  }, []);

  useEffect(() => {
    eventMapRef.current.clear();
    lastRunSeqRef.current = 0;
    setEvents([]);
    setLastSeq(0);
  }, [runId]);

  const isTerminal = Boolean(runStatus && TERMINAL_STATUSES.has(runStatus));

  useEffect(() => {
    if (!runId) return;
    let cancelled = false;

    const catchUpFrom = async (afterSeq: number) => {
      try {
        const res = await getRunEvents(runId, afterSeq);
        if (!cancelled) {
          const { stateChanged } = mergeEvents(res.items);
          if (stateChanged) onStateChangedRef.current();
        }
      } catch {
        // Handled by SSE / polling loop
      }
    };

    void catchUpFrom(lastRunSeqRef.current);

    if (isTerminal) {
      setMode('closed');
      setRetryInSeconds(null);
      return () => {
        cancelled = true;
      };
    }

    if (typeof EventSource === 'undefined') {
      setMode('polling');
      const pollId = window.setInterval(async () => {
        try {
          const res = await getRunEvents(runId, lastRunSeqRef.current);
          if (!cancelled) {
            const { stateChanged } = mergeEvents(res.items);
            if (stateChanged) onStateChangedRef.current();
          }
        } catch {
          if (!cancelled) setMode('offline');
        }
      }, 3000);
      return () => {
        cancelled = true;
        window.clearInterval(pollId);
      };
    }

    let es: EventSource | null = null;
    let retryTimer: number | null = null;
    let pollTimer: number | null = null;
    let sseFailures = 0;

    const startPollingFallback = () => {
      if (cancelled) return;
      setMode('polling');
      setRetryInSeconds(null);
      pollTimer = window.setInterval(async () => {
        try {
          const res = await getRunEvents(runId, lastRunSeqRef.current);
          if (!cancelled) {
            setMode('polling');
            const { stateChanged } = mergeEvents(res.items);
            if (stateChanged) onStateChangedRef.current();
          }
        } catch {
          if (!cancelled) setMode('offline');
        }
      }, 3000);
    };

    const connectSse = () => {
      if (cancelled) return;
      const url = buildApiUrl(
        `/runs/${encodeURIComponent(runId)}/events?after_seq=${lastRunSeqRef.current}`
      );
      es = new EventSource(url, { withCredentials: true });

      es.onopen = () => {
        if (cancelled) return;
        sseFailures = 0;
        setMode('live');
        setRetryInSeconds(null);
      };

      const handleEvent = (raw: MessageEvent) => {
        if (cancelled) return;
        sseFailures = 0;
        try {
          const parsed = JSON.parse(raw.data) as RunEventResponse;
          const prevSeq = lastRunSeqRef.current;
          const { gapDetected, stateChanged } = mergeEvents([parsed]);
          if (gapDetected) {
            void catchUpFrom(prevSeq);
          }
          if (stateChanged) {
            onStateChangedRef.current();
          }
        } catch {
          // ignore malformed event payload
        }
      };

      es.onmessage = handleEvent;
      for (const evtType of SSE_EVENT_TYPES) {
        es.addEventListener(evtType, handleEvent);
      }

      es.onerror = () => {
        if (cancelled) return;
        es?.close();
        es = null;
        sseFailures += 1;

        if (sseFailures >= MAX_SSE_FAILURES) {
          startPollingFallback();
          return;
        }

        const delaySec = computeBackoffSeconds(sseFailures);
        setMode('reconnecting');
        setRetryInSeconds(delaySec);
        retryTimer = window.setTimeout(connectSse, delaySec * 1000);
      };
    };

    connectSse();

    return () => {
      cancelled = true;
      es?.close();
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      if (pollTimer !== null) window.clearInterval(pollTimer);
    };
  }, [runId, isTerminal, attemptEpoch, mergeEvents]);

  return { events, mode, retryInSeconds, lastSeq, reconnect };
}
