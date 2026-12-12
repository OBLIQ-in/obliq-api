# Data Privacy, Document Lifecycle & Retention Policy

`obliq-api` processes financial records, invoices, and tax filings that frequently contain Personally Identifiable Information (PII) such as taxpayer names, PAN, GSTIN, Aadhaar numbers, and bank account details. This policy documents the lifecycle, retention boundaries, residency considerations, and technical controls enforced in code and automated tests.

---

## 1. Zero External Calls with Document Data

**`obliq-api` makes no external network calls with uploaded document bytes, rendered images, or extracted OCR text.**

- All document parsing and optical character recognition runs **100% locally** inside the service container via the `obliq-ocr` engine (PyMuPDF for native text extraction / page rasterization and RapidOCR / ONNX Runtime for OCR) inside an isolated `ProcessPoolExecutor`.
- Document contents and extracted text are **never** sent to third-party LLM APIs, external cloud OCR providers, or third-party object storage.

---

## 2. Document Processing Lifecycle

Every document submitted to `POST /v1/jobs` follows a strictly bounded, ephemeral lifecycle:

1. **Upload & Magic-Byte Validation (`services/storage.py`)**:
   - The first 16 bytes are inspected in memory via `detect_mime()` against an allowlist (`PDF`, `JPEG`, `PNG`, `TIFF`, `GIF`, `BMP`, `WebP`). Invalid payloads raise HTTP `415 Unsupported Media Type` before any disk write.
   - Valid uploads are streamed in 1 MiB chunks to a unique OS temporary file created with `tempfile.NamedTemporaryFile(delete=False, prefix="obliq_upload_", suffix=safe_suffix)`.
   - **Filename isolation**: The temporary file suffix is derived strictly from the detected MIME type (`MIME_TO_SUFFIX`). Client-supplied `upload.filename` values are **never** written to disk paths, logs, database rows, or Redis payloads.
   - Uploads exceeding `MAX_UPLOAD_SIZE_MB` (default `50 MB`) abort immediately (`413 Payload Too Large`) and delete the partial temp file.
2. **Credit Reservation & Background Handoff (`services/jobs.py`)**:
   - Estimated page credits are atomically reserved inside Neon PostgreSQL.
   - A separate unique worker copy is created via `tempfile.mkstemp(prefix="obliq_work_")`, and the initial upload temp file is deleted immediately on exiting the `save_upload_temporarily()` context manager.
   - If job creation in Redis or background task scheduling fails, the worker temp copy is immediately unlinked before propagating the error.
3. **Isolated OCR Execution (`services/ocr.py`, `worker/ocr_worker.py`)**:
   - `_process_job()` executes `ocr_engine.extract(...)` inside `asyncio.wait_for(..., timeout=settings.processing_timeout_seconds)`.
4. **Deterministic Deletion (`finally` + Startup Sweep)**:
   - On **success**, **processing failure**, or **timeout** (`TimeoutError`), the `finally` block in `_process_job()` deterministically deletes the worker temp file (`file_path.unlink()`).
   - On application startup (`main.py` lifespan), `cleanup_orphaned_temp_files(max_age_seconds=1800)` removes any leftover `obliq_upload_*` or `obliq_work_*` files older than 30 minutes in case a replica was terminated abruptly (e.g., `SIGKILL` / OOM).

---

## 3. Logs, Error Messages, and Traces

Platform hosting providers (such as FastAPI Cloud / Hugging Face Spaces / log aggregators) can retain stdout/stderr logs for **up to 14 days on Pro tiers**. Therefore:

- **Forbidden in logs, error messages, and traces**:
  - Raw document bytes or base64 payloads
  - Extracted OCR text
  - Original uploaded filenames (which frequently contain client names, PANs, or tax years)
  - Plaintext API keys (`obliq_live_...`, `obliq_internal_...`), `Authorization` headers, and JWTs
- **Code enforcement**:
  - `JobService` logs only structural metadata (`job_id`, `org`, `estimated_pages`, `actual_pages`, `file_size_bytes`, `processing_time_ms`, `request_id`).
  - `_process_job()` logs only `error_type=type(exc).__name__` on failure—never raw `str(exc)` or tracebacks from OCR extraction—and stores only generic status messages (`"OCR processing timed out"` or `"OCR processing failed"`) in `JobStatusResponse.error_message`.
  - `validation_exception_handler` strips the `"input"` field from FastAPI/Pydantic validation errors before returning or logging.
  - `logging_config.py` applies a `redact_sensitive_data` processor to every `structlog` event, scrubbing `Bearer ...`, `obliq_live_*`, `obliq_internal_*`, and JWT patterns (`eyJ...`).
  - `RedisInstrumentor` in OpenTelemetry sanitizes command arguments (`SETEX ? ?`) so Redis job result values never enter trace spans.

---

## 4. Result Retention (Upstash Redis)

| Redis Key Pattern | Contents | Default TTL | Automatic Deletion |
| :--- | :--- | :--- | :--- |
| `obliq:job:{job_id}` | Job status metadata (`id`, `status`, `page_count`, timestamps, generic `error_code`/`error_message`) | `2 × JOB_RESULT_TTL_SECONDS` (**7,200 s / 2 hours**) | Redis `SETEX` expiry preserved across all status updates via `RedisJobStore.update_job()` |
| `obliq:job:result:{job_id}` | Extracted page text and confidence JSON | `JOB_RESULT_TTL_SECONDS` (**3,600 s / 1 hour**) | Redis `SETEX` auto-expiry |
| `obliq:rate:*` | Per-minute request/page sliding counters | `60 s` window | Redis `EXPIRE` auto-expiry |

Clients should fetch results promptly via `GET /v1/jobs/{job_id}/result` and treat Redis purely as a short-lived transit buffer. Expired keys return HTTP `404 Not Found`.

---

## 5. Account, Usage & Ledger Data Policy (Neon PostgreSQL)

### 5.1 What Is Stored
| Table | Stored Data | Contains Document PII? |
| :--- | :--- | :--- |
| `organisations` | Organisation UUID, name, slug, credit balance, starting grant, status | **No** |
| `users` | User UUID, organisation ID, email, full name, bcrypt password hash, role, active/verified flags, `last_login_at` | **No** (account identity only) |
| `api_keys` | Key UUID, organisation ID, `created_by` user ID, user-chosen key label (`name`), `key_prefix`, keyed BLAKE2b `key_hash`, scopes, `expires_at`, `last_used_at`, `revoked_at` | **No** (plaintext key is never stored) |
| `credit_ledger` | Append-only credit mutations (`entry_type`, `amount`, `balance_after`, `reference_type`, `reference_id`, `idempotency_key`, non-PII numeric metadata) | **No** |
| `usage_records` | `organisation_id`, `api_key_id`, `user_id`, `request_id`, `job_id`, `endpoint`, `status`, `http_status`, `pages_processed`, `credits_charged`, `duration_ms`, `error_code`, `created_at` | **Never** — schema and tests enforce zero filename, text, or document content columns |

### 5.2 Retention Periods
- **Raw `usage_records`**: Retained for **90 days** for operational telemetry and billing verification, after which rows older than 90 days should be purged or aggregated into daily counters during scheduled maintenance.
- **Credit ledger & account records**: Retained for the lifetime of the organisation for billing auditability, or until explicit account deletion.

### 5.3 Account & Data Deletion Procedure
All tenant-owned tables (`users`, `api_keys`, `credit_ledger`, `usage_records`) reference `organisations.id` with `ON DELETE CASCADE`.
1. Verify authorisation from the organisation owner (or compliance ticket).
2. Delete active Redis keys for any recent jobs if immediate purge before the 1–2 hour TTL is requested (`RedisJobStore.delete_job(job_id)`).
3. Inside a Neon PostgreSQL transaction, execute:
   ```sql
   DELETE FROM organisations WHERE id = '<organisation_uuid>';
   ```
   This atomically cascades and removes the organisation, all associated users, API keys, credit ledger entries, and usage records.

---

## 6. Data Residency & Compliance Verification

- **Current infrastructure footprint**:
  - **Compute**: Hugging Face Spaces / FastAPI Cloud application container (check active Space/cloud region in platform settings; tracked under Issue #3 region and disk findings).
  - **Database**: Neon serverless PostgreSQL (region defined in `DATABASE_URL` host, e.g. `aws.neon.tech`).
  - **Cache / Job Store**: Upstash managed Redis (region configured at Upstash database creation).
  - **Disk**: Ephemeral container `/tmp` only; no persistent volume mounts for user uploads.
- **Team / Legal Action Required**: Before onboarding regulated Indian tax (DPDP Act) or EU (GDPR) production workloads, confirm with engineering and legal leads that the provisioned compute, Neon, and Upstash regions satisfy contractual and statutory data-residency obligations (e.g., `ap-south-1` / Mumbai for India residency).

---

## 7. Automated Enforcement

This policy is enforced in CI via [`tests/unit/test_privacy_and_retention.py`](../../tests/unit/test_privacy_and_retention.py):
1. **Temp-file deletion on failure, timeout, and pre-queue errors**: Verifies `obliq_upload_*` and `obliq_work_*` temp files are deleted on OCR failure, timeout, and job-store errors.
2. **Log, error, and usage-record scan**: Submits synthetic documents containing sentinel PII strings and sensitive filenames (`PAN_ABCDE1234F`), plus live-format API keys, across success and failure flows, verifying zero occurrences of sentinel text, filenames, or keys in captured logs, error responses, `JobStatusResponse`, and `UsageRecord` rows.
3. **Job store TTL retention**: Verifies `RedisJobStore.update_job()` preserves key expiration TTLs.
