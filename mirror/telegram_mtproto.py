"""Optional Kurigram (MTProto) helper for large Telegram transfers.

The Bot API only lets a bot download 20 MB and upload 50 MB.  A bot token can
also authenticate over MTProto with an ``api_id``/``api_hash`` pair from
https://my.telegram.org, which raises those limits to 2 GB.  Kurigram is
imported lazily so the bot still runs when it is not installed.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import threading
from pathlib import Path
from typing import Callable, Optional

from .config import Settings
from .errors import JobCancelled, MirrorError
from .utils import CancelToken

logger = logging.getLogger(__name__)

# Telegram lets bot accounts transfer up to 2 GB over MTProto.
MTProto_FILE_LIMIT = 2000 * 1024 * 1024

ProgressCB = Callable[[int, int], None]


class MTProtoError(MirrorError):
    """Kurigram could not complete a Telegram transfer."""


def configured(settings: Settings) -> bool:
    """Return True when both MTProto credentials are present."""
    return bool(settings.telegram_api_id and settings.telegram_api_hash)


def _run(coro):
    """Run a coroutine from synchronous code.

    The job pipeline normally runs in a worker thread, so ``asyncio.run`` is
    enough.  If a caller already has an event loop in this thread, run the
    coroutine in a dedicated thread instead of failing.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    result: dict[str, object] = {}

    def runner() -> None:
        try:
            result["value"] = asyncio.run(coro)
        except BaseException as exc:  # re-raised in the caller's thread
            result["error"] = exc

    thread = threading.Thread(target=runner, name="telegram-mtproto")
    thread.start()
    thread.join()
    error = result.get("error")
    if error is not None:
        raise error
    return result.get("value")


def _client(settings: Settings, name: str):
    try:
        from pyrogram import Client
    except ImportError as exc:  # pragma: no cover - dependency is in requirements
        raise MTProtoError(
            "Kurigram is not installed. Add `kurigram` to requirements.txt."
        ) from exc

    if not configured(settings):
        raise MTProtoError(
            "TELEGRAM_API_ID and TELEGRAM_API_HASH are not configured."
        )
    return Client(
        name=name,
        api_id=int(settings.telegram_api_id),
        api_hash=str(settings.telegram_api_hash),
        bot_token=settings.telegram_token,
        in_memory=True,
        no_updates=True,
        workers=1,
    )


def _message_size(message) -> int:
    """Best-effort size of the media attached to a Pyrogram message."""
    for attribute in (
        "document",
        "video",
        "audio",
        "voice",
        "video_note",
        "animation",
        "sticker",
    ):
        media = getattr(message, attribute, None)
        size = getattr(media, "file_size", 0) if media is not None else 0
        if size:
            return int(size)
    photo = getattr(message, "photo", None)
    if photo is not None:
        sizes = getattr(photo, "sizes", None) or ()
        values = [int(getattr(item, "file_size", 0) or 0) for item in sizes]
        if values:
            return max(values)
    return 0


async def _download(
    settings: Settings,
    chat_id: int,
    message_id: int,
    destination: Path,
    progress: Optional[ProgressCB],
    cancel: Optional[CancelToken],
    max_size: int,
) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if cancel is not None:
        cancel.check()

    client = _client(settings, f"mirror-dl-{secrets.token_hex(4)}")
    try:
        async with client:
            message = await client.get_messages(chat_id, message_id)
            if message is None or getattr(message, "empty", False):
                raise MTProtoError(
                    "Telegram could not find that message. It may have been deleted."
                )

            expected = _message_size(message)
            if max_size > 0 and expected > max_size:
                raise MTProtoError(
                    f"The Telegram file is {expected} bytes, above the "
                    f"{max_size} byte limit."
                )
            if expected > MTProto_FILE_LIMIT:
                raise MTProtoError(
                    "Telegram bots can download files up to 2 GB over MTProto."
                )

            def on_progress(current: int, total: int) -> None:
                if cancel is not None:
                    cancel.check()
                if progress is not None:
                    progress(int(current), int(total or expected or 0))

            result = await client.download_media(
                message,
                file_name=str(destination),
                progress=on_progress,
            )
    except BaseException:
        destination.unlink(missing_ok=True)
        raise

    if not result:
        destination.unlink(missing_ok=True)
        raise MTProtoError("Telegram did not return the downloaded file.")

    path = Path(result)
    if path != destination:
        # Pyrogram appends an extension for some media types.
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.unlink(missing_ok=True)
        path.replace(destination)
        path = destination

    if not path.exists() or path.stat().st_size == 0:
        path.unlink(missing_ok=True)
        raise MTProtoError("Telegram sent an empty file.")
    if max_size > 0 and path.stat().st_size > max_size:
        path.unlink(missing_ok=True)
        raise MTProtoError(
            f"The Telegram file is larger than the {max_size} byte limit."
        )
    return path


async def _upload(
    settings: Settings,
    chat_id: int,
    path: Path,
    caption: str,
    progress: Optional[ProgressCB],
    cancel: Optional[CancelToken],
) -> int:
    size = path.stat().st_size
    if size <= 0:
        raise MTProtoError("The file is empty.")
    if size > MTProto_FILE_LIMIT:
        raise MTProtoError(
            "Telegram bots can upload files up to 2 GB over MTProto."
        )
    if cancel is not None:
        cancel.check()

    def on_progress(current: int, total: int) -> None:
        if cancel is not None:
            cancel.check()
        if progress is not None:
            progress(int(current), int(total or size))

    client = _client(settings, f"mirror-ul-{secrets.token_hex(4)}")
    async with client:
        message = await client.send_document(
            chat_id=chat_id,
            document=str(path),
            file_name=path.name,
            caption=caption[:1024],
            force_document=True,
            progress=on_progress,
        )
    if message is None:
        raise MTProtoError("Telegram did not confirm the upload.")
    return int(message.id)


def _describe(exc: Exception) -> str:
    text = str(exc).strip()
    name = type(exc).__name__
    return f"{name}: {text}" if text else name


def download_message(
    *,
    settings: Settings,
    chat_id: int,
    message_id: int,
    destination: Path,
    progress: Optional[ProgressCB] = None,
    cancel: Optional[CancelToken] = None,
    max_size: int = 0,
) -> Path:
    """Download a replied Telegram message over MTProto."""
    try:
        return _run(
            _download(
                settings,
                int(chat_id),
                int(message_id),
                destination,
                progress,
                cancel,
                int(max_size or 0),
            )
        )
    except (JobCancelled, MTProtoError):
        raise
    except Exception as exc:
        raise MTProtoError(_describe(exc)) from exc


def send_document(
    *,
    settings: Settings,
    chat_id: int,
    path: Path,
    caption: str = "",
    progress: Optional[ProgressCB] = None,
    cancel: Optional[CancelToken] = None,
) -> int:
    """Upload a file to a chat over MTProto and return its message id."""
    try:
        return _run(
            _upload(
                settings,
                int(chat_id),
                path,
                caption or path.name,
                progress,
                cancel,
            )
        )
    except (JobCancelled, MTProtoError):
        raise
    except Exception as exc:
        raise MTProtoError(_describe(exc)) from exc
