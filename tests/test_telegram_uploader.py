from __future__ import annotations

import pytest

from mirror.config import Settings
from mirror.errors import UploadError
from mirror.uploaders.telegram import TelegramUploader, message_link
from mirror.utils import CancelToken


class FakeMTProto:
    MTProto_FILE_LIMIT = 2000 * 1024 * 1024

    def __init__(self, configured: bool = True, fail: bool = False) -> None:
        self._configured = configured
        self._fail = fail
        self.calls: list[dict] = []

    def configured(self, settings: Settings) -> bool:
        return self._configured

    def send_document(self, **kwargs):
        self.calls.append(kwargs)
        if self._fail:
            raise RuntimeError("MTProto is down")
        return 42


class FakeAPI:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def send_document(
        self,
        chat_id: int,
        path,
        *,
        caption: str = "",
        progress=None,
        cancel=None,
    ) -> int:
        self.calls.append(
            {"chat_id": chat_id, "path": path, "caption": caption}
        )
        if progress is not None:
            progress(path.stat().st_size, path.stat().st_size)
        return 7


def make_settings(**overrides) -> Settings:
    values = {"telegram_token": "token"}
    values.update(overrides)
    return Settings(**values)


def test_telegram_uploader_needs_a_chat():
    uploader = TelegramUploader(make_settings(), None, api=FakeAPI())

    usable, reason = uploader.available()

    assert not usable
    assert "inline mode" in reason


def test_telegram_uploader_uses_mtproto_when_configured(tmp_path):
    source = tmp_path / "hello.txt"
    source.write_text("hello")
    mtproto = FakeMTProto()
    api = FakeAPI()
    settings = make_settings(telegram_api_id=123, telegram_api_hash="hash")
    uploader = TelegramUploader(
        settings, -100123, api=api, mtproto_module=mtproto
    )
    updates = []

    result = uploader.upload(
        source, lambda percent, detail: updates.append((percent, detail)), CancelToken()
    )

    assert mtproto.calls[0]["chat_id"] == -100123
    assert mtproto.calls[0]["caption"] == "hello.txt"
    assert result.host == "Telegram"
    assert result.detail == "Sent to this chat"
    assert result.url == message_link(-100123, 42)
    assert api.calls == []
    assert updates[-1][0] == 100.0


def test_telegram_uploader_falls_back_to_the_bot_api(tmp_path):
    source = tmp_path / "hello.txt"
    source.write_text("hello")
    api = FakeAPI()
    uploader = TelegramUploader(
        make_settings(), -100123, api=api, mtproto_module=FakeMTProto(False)
    )

    result = uploader.upload(source, lambda percent, detail: None, CancelToken())

    assert api.calls[0]["chat_id"] == -100123
    assert result.detail == "Sent to this chat"
    assert result.url == message_link(-100123, 7)


def test_telegram_uploader_rejects_large_files_without_mtproto(tmp_path):
    source = tmp_path / "big.bin"
    source.write_bytes(b"x" * 1024)
    uploader = TelegramUploader(
        make_settings(), -100123, api=FakeAPI(), mtproto_module=FakeMTProto(False)
    )

    class HugePath:
        name = "big.bin"

        def is_file(self):
            return True

        def stat(self):
            return type("Stat", (), {"st_size": 51 * 1024 * 1024})()

    with pytest.raises(UploadError, match="TELEGRAM_API_ID"):
        uploader.upload(HugePath(), lambda percent, detail: None, CancelToken())


def test_telegram_uploader_reports_a_failed_large_mtproto_upload(tmp_path):
    source = tmp_path / "hello.txt"
    source.write_text("hello")
    uploader = TelegramUploader(
        make_settings(telegram_api_id=123, telegram_api_hash="hash"),
        -100123,
        api=FakeAPI(),
        mtproto_module=FakeMTProto(True, fail=True),
    )

    class HugePath:
        name = "hello.txt"

        def is_file(self):
            return True

        def stat(self):
            return type("Stat", (), {"st_size": 51 * 1024 * 1024})()

    with pytest.raises(UploadError, match="MTProto"):
        uploader.upload(HugePath(), lambda percent, detail: None, CancelToken())


def test_message_link_for_a_supergroup():
    assert message_link(-1001234567890, 5) == "https://t.me/c/1234567890/5"
