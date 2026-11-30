"""Telegram upload destination (MTProto with a Bot API fallback)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from .. import telegram_mtproto as mtproto
from ..config import Settings
from ..errors import JobCancelled, UploadError
from ..telegram_api import (
    TELEGRAM_BOT_UPLOAD_LIMIT,
    TelegramAPI,
    TelegramAPIError,
)
from ..utils import CancelToken, format_progress, human_size
from .base import ProgressCB, Uploader, UploadResult

logger = logging.getLogger(__name__)


def message_link(chat_id: int, message_id: int) -> str:
    """Build a best-effort deep link for a message sent by the bot."""
    if chat_id < 0 and abs(chat_id) > 10**12:
        internal = abs(chat_id) - 10**12
        return f"https://t.me/c/{internal}/{message_id}"
    return f"tg://openmessage?chat_id={chat_id}&message_id={message_id}"


class TelegramUploader(Uploader):
    name = "telegram"

    def __init__(
        self,
        settings: Settings,
        chat_id: Optional[int],
        *,
        api: Optional[TelegramAPI] = None,
        mtproto_module=mtproto,
    ) -> None:
        self.settings = settings
        self.chat_id = int(chat_id) if chat_id else 0
        self.api = api or TelegramAPI(settings.telegram_token)
        self.mtproto = mtproto_module

    def available(self) -> tuple[bool, str]:
        if not self.chat_id:
            return (
                False,
                "Telegram uploads need a chat. Use /tg as a normal message in a "
                "private chat or group, not in inline mode.",
            )
        return True, ""

    def upload(
        self,
        path: Path,
        progress: ProgressCB,
        cancel: CancelToken,
    ) -> UploadResult:
        if not self.chat_id:
            raise UploadError("Telegram uploads need a chat.")
        if not path.is_file():
            raise UploadError("The downloaded file disappeared before upload.")

        size = path.stat().st_size
        if size <= 0:
            raise UploadError("The file is empty.")
        if size > self.mtproto.MTProto_FILE_LIMIT:
            raise UploadError(
                "Telegram bots can upload files up to "
                f"{human_size(self.mtproto.MTProto_FILE_LIMIT)} over MTProto; "
                f"this file is {human_size(size)}."
            )

        progress(0, "Contacting Telegram…")

        if self.mtproto.configured(self.settings):
            try:
                message_id = self.mtproto.send_document(
                    settings=self.settings,
                    chat_id=self.chat_id,
                    path=path,
                    caption=path.name,
                    progress=lambda current, total: _report(
                        progress, current, total
                    ),
                    cancel=cancel,
                )
            except JobCancelled:
                raise
            except Exception as exc:
                logger.warning("Telegram MTProto upload failed: %s", exc)
                if size > TELEGRAM_BOT_UPLOAD_LIMIT:
                    raise UploadError(
                        f"Telegram MTProto upload failed: {exc}. The Bot API can "
                        "only upload files up to "
                        f"{human_size(TELEGRAM_BOT_UPLOAD_LIMIT)}."
                    ) from exc
            else:
                progress(100.0, format_progress(size, size))
                return UploadResult(
                    url=message_link(self.chat_id, message_id),
                    host="Telegram",
                    detail="Sent to this chat",
                )

        if size > TELEGRAM_BOT_UPLOAD_LIMIT:
            raise UploadError(
                "Telegram uploads above "
                f"{human_size(TELEGRAM_BOT_UPLOAD_LIMIT)} need TELEGRAM_API_ID "
                "and TELEGRAM_API_HASH. Create an application at "
                "https://my.telegram.org and add both values."
            )

        try:
            message_id = self.api.send_document(
                self.chat_id,
                path,
                caption=path.name,
                progress=progress,
                cancel=cancel,
            )
        except TelegramAPIError as exc:
            raise UploadError(f"Telegram upload failed: {exc}") from exc

        progress(100.0, format_progress(size, size))
        return UploadResult(
            url=message_link(self.chat_id, message_id),
            host="Telegram",
            detail="Sent to this chat",
        )


def _report(progress: ProgressCB, current: int, total: int) -> None:
    percent = (current / total * 100.0) if total else None
    progress(percent, format_progress(current, total))
