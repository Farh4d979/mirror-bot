from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from mirror import telegram_mtproto
from mirror.config import Settings
from mirror.errors import JobCancelled
from mirror.utils import CancelToken


class FakeDocument:
    file_size = 10


class FakeMessage:
    document = FakeDocument()
    empty = False
    id = 77


class FakeClient:
    last: "FakeClient | None" = None

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.sent: dict | None = None
        FakeClient.last = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def get_messages(self, chat_id, message_id):
        return FakeMessage()

    async def download_media(self, message, file_name, progress):
        path = Path(file_name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"0123456789")
        progress(10, 10)
        return str(path)

    async def send_document(self, **kwargs):
        self.sent = kwargs
        return SimpleNamespace(id=99)


def fake_pyrogram(monkeypatch) -> None:
    FakeClient.last = None
    monkeypatch.setitem(sys.modules, "pyrogram", SimpleNamespace(Client=FakeClient))


def make_settings(**overrides) -> Settings:
    values = {
        "telegram_token": "123:abc",
        "telegram_api_id": 123,
        "telegram_api_hash": "hash",
    }
    values.update(overrides)
    return Settings(**values)


def test_configured_needs_both_credentials():
    assert telegram_mtproto.configured(make_settings())
    assert not telegram_mtproto.configured(make_settings(telegram_api_hash=None))
    assert not telegram_mtproto.configured(make_settings(telegram_api_id=None))


def test_download_message_uses_a_bot_token_and_reports_progress(
    monkeypatch, tmp_path
):
    fake_pyrogram(monkeypatch)
    updates = []
    destination = tmp_path / "file.bin"

    path = telegram_mtproto.download_message(
        settings=make_settings(),
        chat_id=-100123,
        message_id=5,
        destination=destination,
        progress=lambda current, total: updates.append((current, total)),
    )

    assert path == destination
    assert destination.read_bytes() == b"0123456789"
    assert updates == [(10, 10)]
    assert FakeClient.last is not None
    assert FakeClient.last.kwargs["bot_token"] == "123:abc"
    assert FakeClient.last.kwargs["api_id"] == 123
    assert FakeClient.last.kwargs["api_hash"] == "hash"
    assert FakeClient.last.kwargs["in_memory"] is True
    assert FakeClient.last.kwargs["no_updates"] is True


def test_download_message_rejects_a_file_above_the_limit(monkeypatch, tmp_path):
    fake_pyrogram(monkeypatch)

    with pytest.raises(telegram_mtproto.MTProtoError, match="byte limit"):
        telegram_mtproto.download_message(
            settings=make_settings(),
            chat_id=-100123,
            message_id=5,
            destination=tmp_path / "file.bin",
            max_size=5,
        )


def test_download_message_honours_cancellation(monkeypatch, tmp_path):
    fake_pyrogram(monkeypatch)
    cancel = CancelToken()
    cancel.cancel()

    with pytest.raises(JobCancelled):
        telegram_mtproto.download_message(
            settings=make_settings(),
            chat_id=-100123,
            message_id=5,
            destination=tmp_path / "file.bin",
            cancel=cancel,
        )


def test_send_document_returns_the_message_id(monkeypatch, tmp_path):
    fake_pyrogram(monkeypatch)
    source = tmp_path / "hello.txt"
    source.write_text("hello")

    message_id = telegram_mtproto.send_document(
        settings=make_settings(),
        chat_id=42,
        path=source,
        caption="hello.txt",
    )

    assert message_id == 99
    assert FakeClient.last is not None
    assert FakeClient.last.sent is not None
    assert FakeClient.last.sent["chat_id"] == 42
    assert FakeClient.last.sent["document"] == str(source)
    assert FakeClient.last.sent["caption"] == "hello.txt"
    assert FakeClient.last.sent["force_document"] is True


def test_send_document_rejects_an_empty_file(monkeypatch, tmp_path):
    fake_pyrogram(monkeypatch)
    source = tmp_path / "empty.bin"
    source.write_bytes(b"")

    with pytest.raises(telegram_mtproto.MTProtoError, match="empty"):
        telegram_mtproto.send_document(
            settings=make_settings(), chat_id=42, path=source
        )
