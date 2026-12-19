"""Automated enforcement tests for data privacy, temp cleanup, log redaction, and retention."""

from __future__ import annotations

import asyncio
import io
import logging
import os
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import fakeredis.aioredis
import pytest
import structlog
from fastapi import UploadFile
from sqlalchemy import inspect as sa_inspect

from obliq_api.exceptions import UnsupportedMediaTypeError
from obliq_api.logging_config import configure_logging
from obliq_api.main import create_app
from obliq_api.models.usage_record import UsageRecord
from obliq_api.services.jobs import JobService, _process_job
from obliq_api.services.storage import (
    TEMP_UPLOAD_PREFIX,
    TEMP_WORK_PREFIX,
    cleanup_orphaned_temp_files,
    save_upload_temporarily,
)
from obliq_api.stores.redis_job_store import RedisJobStore

PDF_BYTES = (
    b"%PDF-1.4\n"
    b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj\n"
    b"3 0 obj<</Type/Page/MediaBox[0 0 300 144]/Parent 2 0 R/Resources<<>>>>endobj\n"
    b"xref\n0 4\n0000000000 65535 f\n0000000009 00000 n\n0000000052 00000 n\n"
    b"0000000101 00000 n\ntrailer<</Size 4/Root 1 0 R>>\nstartxref\n178\n%%EOF\n"
)


def _make_upload(content: bytes, filename: str) -> UploadFile:
    return UploadFile(file=io.BytesIO(content), filename=filename)


def _mock_async_session() -> AsyncMock:
    session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_result.scalar_one.return_value = 9999
    session.execute.return_value = mock_result
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    return session


@pytest.mark.asyncio
async def test_temp_files_unique_and_cleaned_up_on_validation_and_submit_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    seen_paths: list[Path] = []
    for i in range(2):
        up = _make_upload(PDF_BYTES, f"John_Doe_PAN_ABCDE1234F_{i}.secret_ext")
        async with save_upload_temporarily(up) as p:
            assert p.exists()
            assert p.parent == tmp_path
            assert p.name.startswith(TEMP_UPLOAD_PREFIX)
            assert p.suffix == ".pdf"  # MIME-derived, not client filename suffix
            assert "ABCDE1234F" not in p.name
            seen_paths.append(p)
        assert not p.exists()

    assert seen_paths[0] != seen_paths[1]
    assert list(tmp_path.iterdir()) == []

    # Invalid file fails and leaves zero temp files
    bad_upload = _make_upload(b"plain text not pdf", "tax_secret.txt")
    with pytest.raises(UnsupportedMediaTypeError):
        async with save_upload_temporarily(bad_upload):
            pass
    assert list(tmp_path.iterdir()) == []

    # JobService.submit cleanup when job_store.create_job raises before task launch
    failing_store = AsyncMock()
    failing_store.create_job = AsyncMock(side_effect=RuntimeError("Redis down"))
    svc = JobService(_mock_async_session(), failing_store, AsyncMock())

    with pytest.raises(RuntimeError, match="Redis down"):
        await svc.submit(
            _make_upload(PDF_BYTES, "client_pan_ABCDE1234F.pdf"),
            organisation_id=uuid4(),
            api_key_id=None,
            is_internal=True,
            request_id="req-submit-fail",
        )

    leftover = list(tmp_path.iterdir())
    assert leftover == [], f"Leaked temp files after submit failure: {leftover}"


@pytest.mark.asyncio
async def test_worker_temp_file_deleted_on_ocr_failure_and_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    import obliq_api.services.jobs as jobs_mod

    mock_session = _mock_async_session()
    mock_session_cm = MagicMock()
    mock_session_cm.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session_cm.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(jobs_mod, "AsyncSessionLocal", lambda: mock_session_cm)

    # 1. Failure during OCR extraction
    work_fail = tmp_path / f"{TEMP_WORK_PREFIX}fail.pdf"
    work_fail.write_bytes(PDF_BYTES)

    job_store = AsyncMock()
    failing_ocr = AsyncMock()
    failing_ocr.extract = AsyncMock(side_effect=RuntimeError("Corrupt PDF page"))

    await _process_job(
        job_store=job_store,
        ocr_engine=failing_ocr,
        job_id=uuid4(),
        file_path=work_fail,
        organisation_id=uuid4(),
        api_key_id=None,
        is_internal=True,
        reserved=0,
        estimated_pages=1,
        request_id="req-ocr-fail",
    )
    assert not work_fail.exists()

    # 2. Timeout during OCR extraction
    work_timeout = tmp_path / f"{TEMP_WORK_PREFIX}timeout.pdf"
    work_timeout.write_bytes(PDF_BYTES)

    async def slow_extract(*args, **kwargs):
        await asyncio.sleep(0.2)
        return {"page_count": 1, "pages": [], "status": "succeeded"}

    slow_ocr = AsyncMock()
    slow_ocr.extract = slow_extract
    monkeypatch.setattr(jobs_mod.settings, "processing_timeout_seconds", 0.02)

    await _process_job(
        job_store=job_store,
        ocr_engine=slow_ocr,
        job_id=uuid4(),
        file_path=work_timeout,
        organisation_id=uuid4(),
        api_key_id=None,
        is_internal=True,
        reserved=0,
        estimated_pages=1,
        request_id="req-ocr-timeout",
    )
    assert not work_timeout.exists()

    # Last status update indicates safe timeout message
    last_update = job_store.update_job.call_args_list[-1].args[1]
    assert last_update["status"] == "failed"
    assert last_update["error_message"] == "OCR processing timed out"


def test_cleanup_orphaned_temp_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    stale_file = tmp_path / f"{TEMP_UPLOAD_PREFIX}stale.pdf"
    fresh_file = tmp_path / f"{TEMP_WORK_PREFIX}fresh.pdf"
    unrelated_file = tmp_path / "other_service_file.tmp"

    for f in (stale_file, fresh_file, unrelated_file):
        f.write_bytes(b"data")

    old_mtime = time.time() - 3600
    os.utime(stale_file, (old_mtime, old_mtime))

    removed = cleanup_orphaned_temp_files(max_age_seconds=1800)
    assert removed == 1
    assert not stale_file.exists()
    assert fresh_file.exists()
    assert unrelated_file.exists()


@pytest.mark.asyncio
async def test_no_pii_fixture_text_filename_or_keys_in_logs_errors_or_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    # Capture all structlog + stdlib logs written during job execution
    configure_logging()
    log_stream = io.StringIO()
    root_logger = logging.getLogger()
    existing_formatter = root_logger.handlers[0].formatter
    stream_handler = logging.StreamHandler(log_stream)
    stream_handler.setFormatter(existing_formatter)
    root_logger.addHandler(stream_handler)

    try:
        import obliq_api.services.jobs as jobs_mod

        sentinel_text = "CONFIDENTIAL_TAXPAYER_PAN_ABCDE1234F_INCOME_999999"
        sentinel_filename = "Riya_Sharma_TaxReturn_PAN_ABCDE1234F.pdf"
        sentinel_api_key = "obliq_live_SuperSecretCustomerKey987654321"

        truth_file = Path("tests/fixtures/golden_fixture_truth.txt")
        golden_snippet = (
            truth_file.read_text(encoding="utf-8").strip().splitlines()[0][:24]
            if truth_file.exists()
            else "GOLDEN_FIXTURE_LINE"
        )

        added_records: list[object] = []
        mock_session = _mock_async_session()
        mock_session.add = lambda obj: added_records.append(obj)
        mock_session_cm = MagicMock()
        mock_session_cm.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session_cm.__aexit__ = AsyncMock(return_value=False)
        monkeypatch.setattr(jobs_mod, "AsyncSessionLocal", lambda: mock_session_cm)

        status_updates: list[dict] = []

        class RecordingJobStore:
            async def create_job(self, job_id, payload, *, ttl=None):
                status_updates.append(payload)

            async def update_job(self, job_id, updates, *, ttl=None):
                status_updates.append(updates)

            async def set_result(self, job_id, result, *, ttl=None):
                pass

        # 1. Success path returning sensitive extracted text + golden fixture text
        work_ok = tmp_path / f"{TEMP_WORK_PREFIX}ok.pdf"
        work_ok.write_bytes(PDF_BYTES)

        ocr_ok = AsyncMock()
        ocr_ok.extract = AsyncMock(
            return_value={
                "page_count": 1,
                "status": "succeeded",
                "processing_time_ms": 42,
                "device": "cpu",
                "pages": [
                    {
                        "page_number": 1,
                        "text": f"{sentinel_text}\n{golden_snippet}",
                        "confidence": 0.99,
                        "method": "text_layer",
                        "reason": "ok",
                        "n_chars": 80,
                        "seconds": 0.04,
                        "status": "ok",
                    }
                ],
            }
        )

        # Also log a simulated accidental secret to confirm redaction processor scrubs it
        test_logger = structlog.get_logger("privacy_test")
        test_logger.info(
            "simulated.auth_header",
            auth=f"Bearer {sentinel_api_key}",
            raw_key=sentinel_api_key,
        )

        await _process_job(
            job_store=RecordingJobStore(),  # type: ignore[arg-type]
            ocr_engine=ocr_ok,
            job_id=uuid4(),
            file_path=work_ok,
            organisation_id=uuid4(),
            api_key_id=uuid4(),
            is_internal=False,
            reserved=1,
            estimated_pages=1,
            request_id="req-privacy-ok",
        )

        # 2. Failure path where OCR exception message tries to leak text, filename, and key
        work_err = tmp_path / f"{TEMP_WORK_PREFIX}err.pdf"
        work_err.write_bytes(PDF_BYTES)

        ocr_err = AsyncMock()
        ocr_err.extract = AsyncMock(
            side_effect=RuntimeError(
                f"Failed parsing {sentinel_filename} text={sentinel_text} key={sentinel_api_key}"
            )
        )

        await _process_job(
            job_store=RecordingJobStore(),  # type: ignore[arg-type]
            ocr_engine=ocr_err,
            job_id=uuid4(),
            file_path=work_err,
            organisation_id=uuid4(),
            api_key_id=uuid4(),
            is_internal=False,
            reserved=1,
            estimated_pages=1,
            request_id="req-privacy-err",
        )

        logs_output = log_stream.getvalue()
        serialized_updates = repr(status_updates)
        usage_records = [r for r in added_records if isinstance(r, UsageRecord)]
        assert len(usage_records) == 2

        usage_dump = repr(
            [
                {
                    col.key: getattr(rec, col.key)
                    for col in sa_inspect(UsageRecord).mapper.column_attrs
                }
                for rec in usage_records
            ]
        )

        for secret in (sentinel_text, sentinel_filename, sentinel_api_key, golden_snippet):
            assert secret not in logs_output, f"Sensitive data leaked into logs: {secret}"
            assert secret not in serialized_updates, (
                f"Sensitive data leaked into job updates: {secret}"
            )
            assert secret not in usage_dump, f"Sensitive data leaked into usage records: {secret}"

        # Confirm UsageRecord schema has zero filename/text/content columns
        usage_col_names = {c.key for c in sa_inspect(UsageRecord).mapper.column_attrs}
        assert not (usage_col_names & {"filename", "file_name", "text", "content", "document"})
    finally:
        root_logger.removeHandler(stream_handler)


@pytest.mark.asyncio
async def test_redis_job_store_preserves_ttl_on_status_updates() -> None:
    fake_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    store = RedisJobStore(redis_url="redis://localhost:6379/0")
    store._client = fake_client

    job_id = uuid4()
    await store.create_job(job_id, {"id": str(job_id), "status": "queued"}, ttl=7200)
    await store.update_job(job_id, {"status": "processing"})
    await store.set_result(job_id, {"page_count": 1, "pages": [], "status": "succeeded"})

    job_ttl = await fake_client.ttl(store._key(job_id))
    result_ttl = await fake_client.ttl(store._result_key(job_id))

    assert job_ttl > 0
    assert result_ttl > 0
    await store.close()


def test_security_md_links_privacy_policy_and_openapi_valid() -> None:
    security_text = Path("SECURITY.md").read_text(encoding="utf-8")
    assert "docs/security/data-privacy-and-retention.md" in security_text

    app = create_app()
    schema = app.openapi()
    assert "ErrorResponse" in schema["components"]["schemas"]
    assert "JobCreatedResponse" in schema["components"]["schemas"]
    assert "402" in schema["paths"]["/v1/jobs"]["post"]["responses"]
    assert "429" in schema["paths"]["/v1/jobs"]["post"]["responses"]
