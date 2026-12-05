import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { listRuns } from '../api/client';
import type { RunListItem } from '../api/types';
import {
  Button,
  Countdown,
  EmptyState,
  ErrorState,
  ResolutionBadge,
  Skeleton,
  StatusBadge,
} from '../components';

const RUN_STATUSES = [
  '',
  'queued',
  'investigating',
  'needs_review',
  'approved',
  'executing',
  'verifying',
  'completed',
  'escalated',
  'failed',
];

const TERMINAL_STATUSES = new Set(['completed', 'escalated', 'failed']);
const PAGE_LIMIT = 25;
const AUTO_REFRESH_MS = 15_000;

function formatWaitingDuration(isoTime: string, nowMs: number): string {
  const diffSec = Math.max(0, Math.floor((nowMs - Date.parse(isoTime)) / 1000));
  if (diffSec < 60) return `${diffSec}s`;
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  return `${hrs}h ${mins % 60}m`;
}

function sortInitialPage(items: RunListItem[]): RunListItem[] {
  const needsReview: RunListItem[] = [];
  const others: RunListItem[] = [];
  for (const item of items) {
    if (item.status === 'needs_review') {
      needsReview.push(item);
    } else {
      others.push(item);
    }
  }
  needsReview.sort((a, b) => {
    if (a.plan_expires_at && b.plan_expires_at) {
      return Date.parse(a.plan_expires_at) - Date.parse(b.plan_expires_at);
    }
    if (a.plan_expires_at) return -1;
    if (b.plan_expires_at) return 1;
    return Date.parse(a.updated_at) - Date.parse(b.updated_at);
  });
  return [...needsReview, ...others];
}

export const RunsListPage: React.FC = () => {
  const navigate = useNavigate();

  const [statusFilter, setStatusFilter] = useState('');
  const [incidentInput, setIncidentInput] = useState('');
  const [incidentFilter, setIncidentFilter] = useState('');

  const [runs, setRuns] = useState<RunListItem[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);

  const [initialLoading, setInitialLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [initialError, setInitialError] = useState<string | null>(null);
  const [loadMoreError, setLoadMoreError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());

  const isFetchingRef = useRef(false);

  const fetchFirstPage = useCallback(
    async (opts?: { background?: boolean }) => {
      if (isFetchingRef.current) return;
      isFetchingRef.current = true;
      if (opts?.background) {
        setRefreshing(true);
      } else {
        setInitialLoading(true);
      }
      setInitialError(null);

      try {
        const res = await listRuns({
          status: statusFilter || undefined,
          incident_id: incidentFilter || undefined,
          limit: PAGE_LIMIT,
        });
        setRuns(sortInitialPage(res.items));
        setNextCursor(res.next_cursor ?? null);
        setHasMore(Boolean(res.has_more));
        setLastUpdated(new Date());
        setNowMs(Date.now());
      } catch (err) {
        if (!opts?.background || runs.length === 0) {
          setInitialError(
            err instanceof Error ? err.message : 'Failed to load runs.'
          );
        }
      } finally {
        setInitialLoading(false);
        setRefreshing(false);
        isFetchingRef.current = false;
      }
    },
    [statusFilter, incidentFilter, runs.length]
  );

  const fetchNextPage = useCallback(async () => {
    if (!nextCursor || loadingMore) return;
    setLoadingMore(true);
    setLoadMoreError(null);
    try {
      const res = await listRuns({
        status: statusFilter || undefined,
        incident_id: incidentFilter || undefined,
        limit: PAGE_LIMIT,
        cursor: nextCursor,
      });
      // Append stably without re-sorting already-displayed rows
      setRuns((prev) => {
        const seen = new Set(prev.map((r) => r.id));
        const appended = res.items.filter((r) => !seen.has(r.id));
        return [...prev, ...appended];
      });
      setNextCursor(res.next_cursor ?? null);
      setHasMore(Boolean(res.has_more));
      setLastUpdated(new Date());
      setNowMs(Date.now());
    } catch (err) {
      setLoadMoreError(
        err instanceof Error ? err.message : 'Failed to load additional runs.'
      );
    } finally {
      setLoadingMore(false);
    }
  }, [nextCursor, loadingMore, statusFilter, incidentFilter]);

  // Initial & filter-change load
  useEffect(() => {
    setRuns([]);
    setNextCursor(null);
    setHasMore(false);
    setLoadMoreError(null);
    void fetchFirstPage();
  }, [statusFilter, incidentFilter]);

  // Auto-refresh on window focus and every 15s while tab is visible
  useEffect(() => {
    const refreshIfVisible = () => {
      if (document.visibilityState === 'visible') {
        void fetchFirstPage({ background: true });
      }
    };

    const intervalId = window.setInterval(refreshIfVisible, AUTO_REFRESH_MS);
    const onFocus = () => refreshIfVisible();
    const onVisibility = () => {
      if (document.visibilityState === 'visible') {
        refreshIfVisible();
      }
    };

    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.clearInterval(intervalId);
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [fetchFirstPage]);

  const handleApplyFilters = (e: React.FormEvent) => {
    e.preventDefault();
    setIncidentFilter(incidentInput.trim());
  };

  const toggleNeedsReviewShortcut = () => {
    setStatusFilter((prev) => (prev === 'needs_review' ? '' : 'needs_review'));
  };

  const handleRowActivate = (
    e: React.MouseEvent | React.KeyboardEvent,
    runId: string
  ) => {
    if (e.target instanceof HTMLElement && e.target.closest('a')) {
      return;
    }
    navigate(`/runs/${runId}`);
  };

  return (
    <div className="stack-md">
      <div className="row-between">
        <h1 style={{ margin: 0 }}>Investigation Runs</h1>
        <div className="row-wrap">
          {lastUpdated && (
            <span
              className="mono"
              data-testid="last-updated"
              style={{ fontSize: 'var(--text-xs)', color: 'var(--text-muted)' }}
            >
              Last updated: {lastUpdated.toLocaleTimeString()}
            </span>
          )}
          <Button
            variant="secondary"
            size="sm"
            loading={refreshing}
            onClick={() => void fetchFirstPage({ background: true })}
          >
            Refresh
          </Button>
        </div>
      </div>

      <form
        onSubmit={handleApplyFilters}
        className="card row-wrap"
        aria-label="Filter runs"
      >
        <div style={{ alignSelf: 'flex-end' }}>
          <Button
            variant={statusFilter === 'needs_review' ? 'primary' : 'secondary'}
            aria-pressed={statusFilter === 'needs_review'}
            onClick={toggleNeedsReviewShortcut}
          >
            Needs Review
          </Button>
        </div>

        <div className="stack-sm" style={{ minWidth: '170px' }}>
          <label htmlFor="filter-status">
            <strong>Status</strong>
          </label>
          <select
            id="filter-status"
            className="select"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            {RUN_STATUSES.map((st) => (
              <option key={st || 'all'} value={st}>
                {st || 'All statuses'}
              </option>
            ))}
          </select>
        </div>

        <div className="stack-sm" style={{ flex: '1 1 220px' }}>
          <label htmlFor="filter-incident">
            <strong>Incident ID</strong>
          </label>
          <input
            id="filter-incident"
            type="text"
            className="input"
            placeholder="UUID (optional)"
            value={incidentInput}
            onChange={(e) => setIncidentInput(e.target.value)}
          />
        </div>

        <div style={{ alignSelf: 'flex-end' }}>
          <Button type="submit" variant="primary">
            Apply
          </Button>
        </div>
      </form>

      {initialLoading && runs.length === 0 && (
        <div className="card">
          <Skeleton lines={5} label="Loading runs…" />
        </div>
      )}

      {initialError && runs.length === 0 && (
        <ErrorState
          title="Unable to load runs"
          message={initialError}
          onRetry={() => void fetchFirstPage()}
        />
      )}

      {!initialLoading && !initialError && runs.length === 0 && (
        <EmptyState
          title="No runs yet"
          description="No investigation runs match the current filters."
        />
      )}

      {runs.length > 0 && (
        <div className="card table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Run ID</th>
                <th scope="col">Incident / Service</th>
                <th scope="col">Severity</th>
                <th scope="col">Status</th>
                <th scope="col">Resolution</th>
                <th scope="col">Waiting / Expiry</th>
                <th scope="col">Calls Used</th>
                <th scope="col">Created / Updated</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => {
                const errCode =
                  typeof run.last_error?.code === 'string'
                    ? run.last_error.code
                    : null;
                const usedCalls = run.max_calls - run.remaining_calls;
                const isTerminal = TERMINAL_STATUSES.has(run.status);
                const resolutionVal =
                  run.resolution ??
                  (run.status === 'escalated'
                    ? 'escalated'
                    : run.status === 'failed'
                      ? 'failed'
                      : null);

                return (
                  <tr
                    key={run.id}
                    tabIndex={0}
                    className="row-focusable"
                    onClick={(e) => handleRowActivate(e, run.id)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        handleRowActivate(e, run.id);
                      }
                    }}
                  >
                    <td className="mono">
                      <Link to={`/runs/${run.id}`}>{run.id.slice(0, 8)}…</Link>
                    </td>
                    <td className="mono" title={run.incident_id}>
                      <div>{run.incident_id.slice(0, 8)}…</div>
                      {run.service && (
                        <div style={{ color: 'var(--text-muted)' }}>
                          {run.service}
                        </div>
                      )}
                    </td>
                    <td className="mono">{run.severity ?? '—'}</td>
                    <td>
                      <StatusBadge
                        status={run.status}
                        resolution={run.resolution}
                        errorCode={errCode}
                      />
                    </td>
                    <td>
                      {isTerminal && resolutionVal ? (
                        <ResolutionBadge
                          resolution={resolutionVal}
                          reason={errCode}
                        />
                      ) : (
                        '—'
                      )}
                    </td>
                    <td className="mono">
                      {run.status === 'needs_review' ? (
                        <div className="stack-sm">
                          <span>
                            Waiting: {formatWaitingDuration(run.updated_at, nowMs)}
                          </span>
                          {run.plan_expires_at && (
                            <span>
                              Expires: <Countdown expiresAt={run.plan_expires_at} />
                            </span>
                          )}
                        </div>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td className="mono">
                      {usedCalls} / {run.max_calls}
                    </td>
                    <td className="mono">
                      <div title={run.created_at}>
                        C: {new Date(run.created_at).toLocaleTimeString()}
                      </div>
                      <div title={run.updated_at}>
                        U: {new Date(run.updated_at).toLocaleTimeString()}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {loadMoreError && (
        <ErrorState
          title="Could not load more runs"
          message={loadMoreError}
          onRetry={() => void fetchNextPage()}
        />
      )}

      {hasMore && nextCursor && (
        <div className="row-wrap" style={{ justifyContent: 'center' }}>
          <Button
            variant="secondary"
            loading={loadingMore}
            onClick={() => void fetchNextPage()}
          >
            Load More
          </Button>
        </div>
      )}
    </div>
  );
};
