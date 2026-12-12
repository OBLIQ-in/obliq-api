# Changelog

All notable changes to `obliq-api` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Added
- Comprehensive OpenAPI documentation (`description`, tags metadata, request/response schema examples, error code tables, rate limits, and credit rules).
- Operational runbooks in `docs/runbooks/`:
  - [`release.md`](docs/runbooks/release.md) (merge, staging, production approval gate, verification)
  - [`incident.md`](docs/runbooks/incident.md) (triage symptoms, dashboards, `fastapi cloud logs`, escalation)
  - [`secret-rotation.md`](docs/runbooks/secret-rotation.md) (API keys, `INTERNAL_KEY`, `DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`, `HF_TOKEN`)
  - [`credit-operations.md`](docs/runbooks/credit-operations.md) (manual grants/adjustments and balance mismatch reconciliation)
- [`docs/security/data-privacy-and-retention.md`](docs/security/data-privacy-and-retention.md) policy linked from `SECURITY.md`.
- Automated privacy and lifecycle enforcement tests in `tests/unit/test_privacy_and_retention.py`.
- Startup sweep (`cleanup_orphaned_temp_files()`) for stale `obliq_upload_*` and `obliq_work_*` temp files.
- Structured log redaction processor (`redact_sensitive_data`) scrubbing API keys, Bearer tokens, and JWTs.

### Fixed
- Preserved Redis key expiration TTL across status updates in `RedisJobStore.update_job()`.
- Guaranteed worker temp copy cleanup in `JobService.submit()` if job queueing fails before background task launch.
- Derived temp file extensions strictly from magic-byte detected MIME type so client filenames never touch disk.
- Removed raw exception strings and validation `input` echoes from failure logs and job status `error_message` fields.

---

## [0.1.0] - 2026-11-17

### Added
- Core asynchronous OCR API (`/v1/jobs`, `/v1/jobs/{id}`, `/v1/jobs/{id}/result`) wrapping `obliq-ocr` (PyMuPDF + RapidOCR/ONNX) inside an isolated `ProcessPoolExecutor`.
- Multi-tenant authentication with scoped BLAKE2b-hashed API keys (`obliq_live_`, `obliq_internal_`) and JWT dashboard auth (`/v1/auth/register`, `/v1/auth/login`, `/v1/auth/refresh`, `/v1/auth/me`).
- Append-only organisation credit ledger (`reserve`, `settle`, `refund`, `grant`) backed by Neon PostgreSQL.
- Ephemeral Redis job state, result TTL caching, and per-minute request/page rate limiting backed by Upstash Redis.
- Developer portal UI (`/dashboard/keys`, `/dashboard/usage`, `/dashboard/docs`) with in-UI authentication modal, dynamic usage analytics, heatmaps, and static stack logos.
- Official TypeScript/JavaScript SDK (`@obliq/client` in `packages/client/`).
- CI/CD workflows (Ruff, Mypy, Pytest coverage, Gitleaks, CodeQL, pip-audit, Staging/Production Hugging Face Spaces deployment, smoke tests, and scheduled accuracy/latency canary).

---

## Release Notes Process

1. **During development**: Every user-facing or operational PR adds a concise entry under `## [Unreleased]` grouped under `Added`, `Changed`, `Deprecated`, `Removed`, `Fixed`, or `Security`.
2. **Preparing a release**:
   - Ensure `main` has passed Staging deploy and smoke verification.
   - Bump `version` in `pyproject.toml`, `src/obliq_api/main.py`, and `src/obliq_api/schemas/common.py`.
   - Rename `## [Unreleased]` entries into `## [X.Y.Z] - YYYY-MM-DD` and add a fresh empty `## [Unreleased]` section at the top.
3. **Tagging & Publishing**:
   - Create an annotated tag on the verified release commit:
     ```bash
     git tag -a vX.Y.Z -m "Release vX.Y.Z"
     git push origin vX.Y.Z
     ```
   - Create a GitHub Release from tag `vX.Y.Z` using the matching `CHANGELOG.md` section as the release notes body.
