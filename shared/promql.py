"""Canonical server-side PromQL templates shared by Feature 2.6 tools and Feature 10 verifier."""

from __future__ import annotations

PROMQL_TEMPLATES: dict[str, str] = {
    "error_rate": 'sum(rate(http_requests_total{{service="{service}",status=~"5.."}}[{range}])) / sum(rate(http_requests_total{{service="{service}"}}[{range}]))',
    "request_rate": 'sum(rate(http_requests_total{{service="{service}"}}[{range}]))',
    "latency_p50": 'histogram_quantile(0.50, sum(rate(http_request_duration_seconds_bucket{{service="{service}"}}[{range}])) by (le))',
    "latency_p95": 'histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket{{service="{service}"}}[{range}])) by (le))',
    "latency_p99": 'histogram_quantile(0.99, sum(rate(http_request_duration_seconds_bucket{{service="{service}"}}[{range}])) by (le))',
    "db_pool_in_use": 'db_pool_connections_in_use{{service="{service}"}}',
    "db_pool_wait_seconds": 'rate(db_pool_wait_duration_seconds_sum{{service="{service}"}}[{range}]) / rate(db_pool_wait_duration_seconds_count{{service="{service}"}}[{range}])',
    "dependency_latency_p95": 'histogram_quantile(0.95, sum(rate(dependency_request_duration_seconds_bucket{{service="{service}"}}[{range}])) by (le))',
    "dependency_errors_rate": 'sum(rate(dependency_requests_total{{service="{service}",status=~"5.."}}[{range}])) / sum(rate(dependency_requests_total{{service="{service}"}}[{range}]))',
}
