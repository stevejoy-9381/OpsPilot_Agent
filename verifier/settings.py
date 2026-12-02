"""Environment configuration for the Independent Recovery Verifier service."""

from __future__ import annotations

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from verifier.criteria import (
    HealthLimits,
    ProbeConfig,
    WindowConfig,
    load_default_health_limits,
)


class VerifierSettings(BaseSettings):
    """Settings for opspilot-verifier loaded from environment variables."""

    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)

    database_url: SecretStr = Field(
        default=SecretStr(
            "postgresql+psycopg://opspilot_verifier:opspilot_verifier_dev_pw@postgres:5432/opspilot"
        ),
        alias="DATABASE_URL",
    )
    lab_database_url: SecretStr | None = Field(default=None, alias="LAB_DATABASE_URL")
    prometheus_url: str = Field(default="http://prometheus:9090", alias="PROMETHEUS_URL")
    gateway_base_url: str = Field(default="http://gateway:8000", alias="GATEWAY_BASE_URL")

    poll_interval_seconds: float = Field(default=1.0, ge=0.05, alias="VERIFIER_POLL_SECONDS")
    lease_seconds: int = Field(default=30, ge=5, alias="VERIFIER_LEASE_SECONDS")
    heartbeat_seconds: float = Field(default=5.0, ge=0.5, alias="VERIFIER_HEARTBEAT_SECONDS")

    pre_window_seconds: int = Field(default=30, ge=5, alias="VERIFIER_PRE_SECONDS")
    settle_seconds: int = Field(default=10, ge=0, alias="VERIFIER_SETTLE_SECONDS")
    interval_seconds: int = Field(default=15, ge=1, alias="VERIFIER_INTERVAL_SECONDS")
    required_consecutive: int = Field(default=2, ge=1, alias="VERIFIER_REQUIRED_CONSECUTIVE")
    deadline_seconds: int = Field(default=90, ge=1, alias="VERIFIER_DEADLINE_SECONDS")
    watchdog_grace_seconds: int = Field(default=30, ge=1, alias="VERIFIER_WATCHDOG_GRACE_SECONDS")

    min_pre_requests: int = Field(default=20, ge=1, alias="VERIFIER_MIN_PRE_REQUESTS")
    min_interval_requests: int = Field(default=50, ge=1, alias="VERIFIER_MIN_INTERVAL_REQUESTS")
    load_rps_min_ratio: float = Field(default=0.50, gt=0.0, alias="VERIFIER_LOAD_RPS_MIN_RATIO")
    load_rps_max_ratio: float = Field(default=2.00, gt=0.0, alias="VERIFIER_LOAD_RPS_MAX_RATIO")
    min_error_rate_improvement: float = Field(
        default=0.50, ge=0.0, le=1.0, alias="VERIFIER_MIN_ERROR_IMPROVEMENT"
    )
    min_latency_improvement: float = Field(
        default=0.25, ge=0.0, le=1.0, alias="VERIFIER_MIN_LATENCY_IMPROVEMENT"
    )
    max_prometheus_lag_seconds: float = Field(
        default=15.0, ge=0.0, alias="VERIFIER_MAX_PROMETHEUS_LAG_SECONDS"
    )
    max_clock_skew_seconds: float = Field(
        default=5.0, ge=0.0, alias="VERIFIER_MAX_CLOCK_SKEW_SECONDS"
    )
    probe_error_tolerance: float = Field(
        default=0.05, ge=0.0, le=1.0, alias="VERIFIER_PROBE_ERROR_TOLERANCE"
    )
    probe_requests_per_interval: int = Field(
        default=5, ge=1, alias="VERIFIER_PROBE_REQUESTS_PER_INTERVAL"
    )
    probe_product_id: int = Field(default=9999, ge=1, alias="VERIFIER_PROBE_PRODUCT_ID")
    probe_qty: int = Field(default=1, ge=1, alias="VERIFIER_PROBE_QTY")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    def to_health_limits(self) -> HealthLimits:
        """Builds HealthLimits with all window and probe settings hashed into verifier_version."""
        windows = WindowConfig(
            pre_seconds=self.pre_window_seconds,
            settle_seconds=self.settle_seconds,
            interval_seconds=self.interval_seconds,
            required_consecutive=self.required_consecutive,
            deadline_seconds=self.deadline_seconds,
            min_pre_requests=self.min_pre_requests,
            min_interval_requests=self.min_interval_requests,
            load_rps_min_ratio=self.load_rps_min_ratio,
            load_rps_max_ratio=self.load_rps_max_ratio,
            min_error_rate_improvement=self.min_error_rate_improvement,
            min_latency_improvement=self.min_latency_improvement,
            max_prometheus_lag_seconds=self.max_prometheus_lag_seconds,
            max_clock_skew_seconds=self.max_clock_skew_seconds,
            probe_error_tolerance=self.probe_error_tolerance,
        )
        probe = ProbeConfig(
            requests_per_interval=self.probe_requests_per_interval,
            product_id=self.probe_product_id,
            qty=self.probe_qty,
        )
        return load_default_health_limits(windows=windows, probe=probe)
