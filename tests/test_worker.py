from __future__ import annotations

import pytest

from mirror import remote, worker
from mirror.config import Settings
from mirror.dumper import normalize_partitions
from mirror.errors import DownloadError
from mirror.jobs import new_job
from mirror.uploaders.base import UploadResult


def make_settings(**overrides) -> Settings:
    values = {"telegram_token": "token"}
    values.update(overrides)
    return Settings(**values)


def base_payload(**overrides):
    payload = {
        "version": remote.PAYLOAD_VERSION,
        "job_id": "abcd1234",
        "user_id": 1,
        "user_name": "Launcher",
        "chat_id": 2,
        "message_id": 77,
        "source": "https://example.com/ota.zip",
        "source_kind": "url",
        "host": "gofile",
        "dump_partitions": [],
        "file_id": None,
        "file_name": None,
        "file_size": None,
        "settings": {},
    }
    payload.update(overrides)
    return payload


def test_job_from_payload_rebuilds_a_telegram_job():
    payload = base_payload(
        source_kind="telegram_file",
        source="ota.zip",
        file_id="telegram-file",
        file_name="../../ota.zip",
        file_size=1234,
        telegram_chat_id=-100123,
        telegram_message_id=7,
        dump_partitions=["boot", "vendor"],
        compress=True,
        user_name="<script>",
    )

    job, message_id = worker.job_from_payload(payload, make_settings())

    assert message_id == 77
    assert job.id == "abcd1234"
    assert job.user_id == 1
    assert job.chat_id == 2
    assert job.source_kind == "telegram_file"
    assert job.telegram_file_id == "telegram-file"
    assert job.telegram_chat_id == -100123
    assert job.telegram_message_id == 7
    assert job.file_name.endswith("ota.zip")
    assert "/" not in job.file_name
    assert job.file_size == 1234
    assert job.dump_partitions == normalize_partitions(["boot", "vendor"])
    assert job.compress is True
    assert job.status == "running"
    assert job.stage == "resolving"


def test_job_from_payload_rejects_bad_versions_and_fields():
    with pytest.raises(remote.RemoteJobError, match="version"):
        worker.job_from_payload(base_payload(version=99), make_settings())

    with pytest.raises(remote.RemoteJobError, match="required fields"):
        worker.job_from_payload(base_payload(chat_id=None), make_settings())

    with pytest.raises(remote.RemoteJobError, match="unknown source"):
        worker.job_from_payload(base_payload(source_kind="carrier_pigeon"), make_settings())

    with pytest.raises(remote.RemoteJobError, match="no source link"):
        worker.job_from_payload(base_payload(source=""), make_settings())

    with pytest.raises(remote.RemoteJobError, match="no Telegram file id"):
        worker.job_from_payload(
            base_payload(source_kind="telegram_file", file_id=None),
            make_settings(),
        )

    with pytest.raises(remote.RemoteJobError, match="dump partitions"):
        worker.job_from_payload(
            base_payload(dump_partitions="boot"),
            make_settings(),
        )

    with pytest.raises(remote.RemoteJobError, match="compression flag"):
        worker.job_from_payload(
            base_payload(compress="yes"),
            make_settings(),
        )


def test_worker_settings_apply_controller_limits_and_credentials():
    settings = make_settings()
    updated = worker._settings_from_payload(
        settings,
        {
            "max_file_size": 123,
            "job_timeout": 600,
            "multi_file_mode": "zip",
            "ytdlp_format": "best",
            "gofile_token": "gofile",
            "pixeldrain_api_key": "pixeldrain",
            "telegram_api_id": 123456,
            "telegram_api_hash": "abcdef",
        },
    )

    assert updated.max_file_size == 123
    assert updated.job_timeout == 600
    assert updated.multi_file_mode == "zip"
    assert updated.ytdlp_format == "best"
    assert updated.gofile_token == "gofile"
    assert updated.pixeldrain_api_key == "pixeldrain"
    assert updated.telegram_api_id == 123456
    assert updated.telegram_api_hash == "abcdef"


def test_worker_settings_keep_repository_credentials_when_payload_is_blank():
    settings = make_settings(
        max_file_size=42,
        gofile_token="keep-gofile",
        pixeldrain_api_key="keep-pixeldrain",
    )
    updated = worker._settings_from_payload(
        settings,
        {"gofile_token": "", "pixeldrain_api_key": ""},
    )

    assert updated.max_file_size == 42
    assert updated.gofile_token == "keep-gofile"
    assert updated.pixeldrain_api_key == "keep-pixeldrain"


def test_worker_settings_reject_invalid_limits():
    with pytest.raises(remote.RemoteJobError, match="invalid settings"):
        worker._settings_from_payload(make_settings(), {"max_file_size": -1})

    with pytest.raises(remote.RemoteJobError, match="invalid settings"):
        worker._settings_from_payload(make_settings(), {"job_timeout": 10})

    with pytest.raises(remote.RemoteJobError, match="invalid settings"):
        worker._settings_from_payload(make_settings(), {"max_file_size": "huge"})


class FakeReporter:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, *, force: bool = False) -> None:
        self.calls += 1


class NoDownloadAPI:
    def download_file(self, *args, **kwargs):
        raise AssertionError("The Bot API should not be used when MTProto works.")


def telegram_job(**overrides):
    file_name = overrides.pop("file_name", "big.bin")
    file_size = overrides.pop("file_size", None)
    job = new_job(
        user_id=1,
        chat_id=2,
        source=file_name,
        host="gofile",
        source_kind="telegram_file",
        telegram_file_id="file-id",
        **overrides,
    )
    job.update(file_name=file_name, file_size=file_size)
    return job


def test_worker_uses_mtproto_for_telegram_downloads(tmp_path, monkeypatch):
    settings = make_settings(
        download_dir=tmp_path,
        telegram_api_id=123,
        telegram_api_hash="hash",
    )
    job = telegram_job(
        telegram_chat_id=-100123,
        telegram_message_id=9,
        file_size=21 * 1024 * 1024,
    )
    captured = {}

    def fake_download(**kwargs):
        captured.update(kwargs)
        destination = kwargs["destination"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"data")
        kwargs["progress"](4, 4)
        return destination

    monkeypatch.setattr(worker.telegram_mtproto, "download_message", fake_download)

    worker._download_telegram_source(
        NoDownloadAPI(), job, settings, FakeReporter()
    )

    assert captured["chat_id"] == -100123
    assert captured["message_id"] == 9
    assert captured["max_size"] == worker.telegram_mtproto.MTProto_FILE_LIMIT
    assert job.local_path.read_bytes() == b"data"
    assert job.file_size == 4
    assert job.percent == 100.0


def test_worker_uses_bot_api_for_small_telegram_downloads(tmp_path):
    settings = make_settings(download_dir=tmp_path)
    job = telegram_job(file_size=1024)
    calls = []

    class FakeAPI:
        def download_file(self, file_id, path, *, max_size, cancel):
            calls.append((file_id, max_size))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"data")
            return path

    worker._download_telegram_source(FakeAPI(), job, settings, FakeReporter())

    assert calls == [("file-id", worker.TELEGRAM_FILE_LIMIT)]
    assert job.local_path.read_bytes() == b"data"


def test_worker_rejects_large_telegram_download_without_mtproto(tmp_path):
    settings = make_settings(download_dir=tmp_path)
    job = telegram_job(file_size=21 * 1024 * 1024)

    with pytest.raises(DownloadError, match="20 MB"):
        worker._download_telegram_source(
            NoDownloadAPI(), job, settings, FakeReporter()
        )


class FakeAPI:
    def __init__(self) -> None:
        self.edits = []
        self.inline_edits = []
        self.deleted = []
        self.sent = []
        self.delete_result = True

    def edit_message(self, chat_id, message_id, text, *, reply_markup=None):
        self.edits.append((chat_id, message_id, text, reply_markup))

    def edit_inline_message(self, inline_message_id, text, *, reply_markup=None):
        self.inline_edits.append((inline_message_id, text, reply_markup))

    def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))
        return self.delete_result

    def send_message(self, chat_id, text, *, reply_markup=None):
        self.sent.append((chat_id, text, reply_markup))
        return 1


def running_job():
    job = new_job(user_id=1, chat_id=2, source="https://example.com/a.zip", host="gofile")
    job.update(status="running", stage="downloading", detail="1 MB / 2 MB")
    return job


def test_progress_reporter_throttles_unchanged_cards():
    api = FakeAPI()
    job = running_job()
    reporter = worker.ProgressReporter(api, job, 55, interval=0)

    reporter(force=True)
    reporter(force=True)

    assert len(api.edits) == 1
    assert "Downloading" in api.edits[0][2]
    assert api.edits[0][3]["inline_keyboard"][0][0]["callback_data"] == f"cancel:{job.id}"

    job.update(detail="2 MB / 2 MB")
    reporter(force=True)
    assert len(api.edits) == 2


def test_progress_reporter_skips_edits_inside_the_interval():
    api = FakeAPI()
    job = running_job()
    reporter = worker.ProgressReporter(api, job, 55, interval=60)

    reporter(force=True)
    job.update(detail="changed")
    reporter()

    assert len(api.edits) == 1


def test_deliver_final_deletes_then_sends():
    api = FakeAPI()
    job = running_job()

    worker._deliver_final(api, job, 55, "done")

    assert api.deleted == [(2, 55)]
    assert api.sent == [(2, "done", None)]
    assert api.edits == []


def test_deliver_final_edits_when_delete_is_not_allowed():
    api = FakeAPI()
    api.delete_result = False
    job = running_job()

    worker._deliver_final(api, job, 55, "done")

    assert api.edits
    assert api.edits[0][2] == "done"
    assert api.sent == []


def test_progress_reporter_edits_an_inline_message():
    api = FakeAPI()
    job = running_job()
    job.update(inline_message_id="inline-1")
    reporter = worker.ProgressReporter(api, job, 0, interval=0)

    reporter(force=True)

    assert api.edits == []
    assert len(api.inline_edits) == 1
    inline_message_id, text, keyboard = api.inline_edits[0]
    assert inline_message_id == "inline-1"
    assert "Downloading" in text
    assert keyboard["inline_keyboard"][0][0]["callback_data"] == f"cancel:{job.id}"


def test_deliver_final_edits_an_inline_message_without_deleting():
    api = FakeAPI()
    job = running_job()
    job.update(inline_message_id="inline-1")

    worker._deliver_final(api, job, 0, "done")

    assert api.deleted == []
    assert api.sent == []
    assert api.inline_edits[0][0] == "inline-1"
    assert api.inline_edits[0][1] == "done"
    assert api.inline_edits[0][2] == {"inline_keyboard": []}


def test_job_from_payload_accepts_an_inline_message_id():
    payload = base_payload(
        chat_id=0,
        message_id=0,
        inline_message_id="inline-1",
    )

    job, message_id = worker.job_from_payload(payload, make_settings())

    assert message_id == 0
    assert job.inline_message_id == "inline-1"


def test_job_from_payload_defaults_unknown_file_size():
    payload = base_payload(file_size="nonsense")

    job, _ = worker.job_from_payload(payload, make_settings())

    assert job.file_size is None


def test_final_dump_card_uses_each_uploaded_partition():
    job = new_job(
        user_id=1,
        chat_id=2,
        source="https://example.com/ota.zip",
        host="gofile",
        dump_partitions=("boot", "vendor"),
    )
    results = (
        UploadResult(url="https://gofile.io/d/boot", host="Gofile", file_name="boot.img", size=10),
        UploadResult(url="https://gofile.io/d/vendor", host="Gofile", file_name="vendor.img", size=20),
    )
    job.update(
        status="done",
        stage="done",
        result=results[0],
        results=results,
        file_name="boot.img, vendor.img",
        file_size=30,
    )

    text = worker.render_final(job)

    assert "Partition dump complete" in text
    assert "https://gofile.io/d/boot" in text
    assert "https://gofile.io/d/vendor" in text
    assert "boot.img" in text
    assert "vendor.img" in text
