"""Cross-cutting infra imports and behaves with safe defaults (no secrets required)."""

from __future__ import annotations

from autosfx.config import Settings, get_settings
from autosfx.errors import AutoSfxError, ErrorCode, ValidationError
from autosfx.logging import configure_logging, get_logger
from autosfx.metrics import NoOpMetrics, get_metrics, set_metrics, timed


def test_settings_have_defaults_without_env() -> None:
    settings = Settings(_env_file=None)
    assert settings.s3_bucket == "autosfx"
    assert settings.max_duration_seconds == 120
    assert settings.redis_url.startswith("redis://")


def test_get_settings_is_cached() -> None:
    assert get_settings() is get_settings()


def test_logging_configures_and_logs() -> None:
    configure_logging(level="DEBUG", json_output=True)
    get_logger("test").info("hello", k="v")  # must not raise


def test_metrics_noop_and_timer() -> None:
    set_metrics(NoOpMetrics())
    with timed("unit.test", phase="x"):
        pass
    get_metrics().incr("unit.counter", 2, label="y")  # must not raise


def test_error_taxonomy_defaults() -> None:
    err = ValidationError()
    assert err.code is ErrorCode.INVALID_INPUT
    assert err.retryable is False
    assert isinstance(err, AutoSfxError)
    custom = AutoSfxError("boom", code=ErrorCode.TIMEOUT, retryable=True)
    assert custom.code is ErrorCode.TIMEOUT and custom.retryable is True
