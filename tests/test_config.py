from __future__ import annotations

import pytest

from mirror.config import load_settings


def test_load_settings(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("ALLOWED_USER_IDS", "1, 2, -3")
    monkeypatch.setenv("MAX_FILE_SIZE", "1G")
    monkeypatch.setenv("MAX_CONCURRENT_JOBS", "3")
    settings = load_settings()
    assert settings.telegram_token == "123:abc"
    assert settings.allowed_user_ids == frozenset({1, 2, -3})
    assert settings.max_file_size == 1024**3
    assert settings.max_concurrent_jobs == 3


def test_load_settings_zero_means_unlimited(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("MAX_FILE_SIZE", "0")
    settings = load_settings()
    assert settings.max_file_size == 0


def test_load_settings_reads_mtproto_credentials(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_API_ID", "123456")
    monkeypatch.setenv("TELEGRAM_API_HASH", "abcdef")
    settings = load_settings()
    assert settings.telegram_api_id == 123456
    assert settings.telegram_api_hash == "abcdef"


def test_load_settings_ignores_bad_mtproto_api_id(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_API_ID", "not-a-number")
    settings = load_settings()
    assert settings.telegram_api_id is None


def test_load_settings_falls_back_on_bad_values(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("MAX_CONCURRENT_JOBS", "0")
    monkeypatch.setenv("MULTI_FILE_MODE", "nonsense")
    settings = load_settings()
    assert settings.max_concurrent_jobs == 1
    assert settings.multi_file_mode == "largest"


def test_token_is_required(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    with pytest.raises(RuntimeError):
        load_settings()


def test_local_mode_enables_automatic_handoff(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("LOCAL_MODE", "1")
    monkeypatch.delenv("AUTO_HANDOFF", raising=False)
    settings = load_settings()
    assert settings.local_mode is True
    assert settings.auto_handoff is True


def test_auto_handoff_can_be_disabled(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("LOCAL_MODE", "1")
    monkeypatch.setenv("AUTO_HANDOFF", "0")
    settings = load_settings()
    assert settings.local_mode is True
    assert settings.auto_handoff is False


def test_remote_job_settings(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("REMOTE_JOBS", "1")
    monkeypatch.setenv("REMOTE_JOB_KEY", "fernet-key")
    monkeypatch.setenv("REMOTE_WORKFLOW", "custom-job.yml")
    monkeypatch.setenv("REMOTE_STATE_FILE", "state/remote.json")
    settings = load_settings()
    assert settings.remote_jobs is True
    assert settings.remote_job_key == "fernet-key"
    assert settings.remote_workflow == "custom-job.yml"
    assert settings.remote_state_file.name == "remote.json"
