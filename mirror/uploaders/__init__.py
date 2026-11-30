"""Upload destination registry."""

from __future__ import annotations

from ..config import Settings
from .base import Uploader, UploadResult as UploadResult
from .gofile import GofileUploader
from .pixeldrain import PixeldrainUploader
from .telegram import TelegramUploader


def get_uploader(
    name: str, settings: Settings, *, chat_id: int | None = None
) -> Uploader:
    if name == "gofile":
        return GofileUploader(settings.gofile_token)
    if name == "pixeldrain":
        return PixeldrainUploader(settings.pixeldrain_api_key)
    if name == "telegram":
        return TelegramUploader(settings, chat_id)
    raise ValueError(f"Unknown upload host: {name}")
