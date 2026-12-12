---
title: Obliq API
emoji: 🚀
colorFrom: indigo
colorTo: blue
sdk: gradio
sdk_version: 4.44.1
python_version: "3.11"
app_file: app.py
pinned: false
---

# obliq-api

High-throughput asynchronous HTTP OCR and document extraction service wrapping `obliq-ocr` (PyMuPDF + RapidOCR/ONNX), built for Chartered Accountant (CA) firms, tax/compliance workflows, `obliq-in-app`, and external API integrations.

## Purpose & Architecture

`obliq-api` exposes `obliq-ocr` over a stateless, multi-tenant HTTP API so non-Python clients (such as the Next.js web application) and backend pipelines can extract text from digital and scanned PDFs/images without embedding ONNX/PyMuPDF locally.

| Layer | Technology | Role |
| :--- | :--- | :--- |
| **Runtime** | Python 3.11+ · FastAPI · Uvicorn | HTTP API, developer portal UI (`/dashboard/*`), isolated `ProcessPoolExecutor` OCR workers |
| **Primary Database** | **Neon** (serverless PostgreSQL) | Organisations, users, hashed API keys, append-only `credit_ledger`, `usage_records` |
| **Job & Rate Store** | **Upstash** (managed Redis) | Ephemeral job state, TTL-expiring OCR results (`3600s`), per-minute rate limits |
| **Authentication** | JWT + keyed BLAKE2b API keys | Short-lived JWTs for dashboard/org routes; `obliq_live_` / `obliq_internal_` keys for OCR jobs |
| **Observability** | `structlog` + OpenTelemetry | Structured JSON logs (auto-redacted), OTLP traces & custom OCR histograms/counters |

> **Privacy Guarantee**: Uploaded files are validated by magic bytes, processed locally inside isolated ephemeral temp files, and deleted immediately on completion, failure, or timeout. **`obliq-api` never sends document content or extracted text to any external service.** See the [Data Privacy & Retention Policy](docs/security/data-privacy-and-retention.md).

---

## Local Run

### 1. Prerequisites
- **Python 3.11** (supported `>=3.10,<3.13`)
- **Neon** PostgreSQL database (pooled URL) or local PostgreSQL
- **Upstash** Redis (`rediss://...`) or local Redis (`redis://localhost:6379/0`)

### 2. Provision Neon & Upstash (Recommended)
- **Neon (Postgres)**: Create a project at [console.neon.tech](https://console.neon.tech), copy the **Pooled connection** string, switch prefix to `postgresql+asyncpg://`, and retain `?sslmode=require`.
- **Upstash (Redis)**: Create a database at [console.upstash.com](https://console.upstash.com) and copy the `rediss://` TLS Redis URL.

### 3. Install & Migrate
```bash
python -m venv .venv
# macOS / Linux: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1

pip install --upgrade pip
pip install -e ".[dev]"

cp .env.example .env
# Edit .env with DATABASE_URL, REDIS_URL, and a 32+ char SECRET_KEY

alembic upgrade head
```

### 4. Start the Server
```bash
uvicorn obliq_api.main:app --reload --port 8000
# or using FastAPI CLI:
fastapi dev src/obliq_api/main.py
```

Once running locally:
- Developer Portal UI: http://localhost:8000/dashboard/keys
- Swagger / OpenAPI UI (disabled in production): http://localhost:8000/docs
- ReDoc (disabled in production): http://localhost:8000/redoc
- Health & Readiness: http://localhost:8000/health and http://localhost:8000/ready

### 5. Run Verification Checks Locally
```bash
pytest --cov=obliq_api --cov-report=term-missing
ruff check .
ruff format --check .
mypy src
```

---

## Configuration Variables

All settings are loaded from environment variables or `.env` via [`src/obliq_api/config.py`](src/obliq_api/config.py).

| Variable | Required | Default | Description |
| :--- | :--- | :--- | :--- |
| `DATABASE_URL` | **Yes** | — | Pooled PostgreSQL URL (`postgresql+asyncpg://...`) |
| `REDIS_URL` | **Yes** | — | Redis URL (`rediss://...` for Upstash TLS) |
| `SECRET_KEY` | **Yes** | — | Signing & key-hashing secret (min 32 chars; changing it invalidates existing JWTs & API keys) |
| `APP_ENV` | No | `development` | `development`, `staging`, or `production` (controls JSON logs & `/docs` visibility) |
| `APP_NAME` | No | `obliq-api` | Application identifier |
| `PORT` | No | `8000` | HTTP bind port (`7860` on Hugging Face Spaces) |
| `DEBUG` | No | `false` | Enables permissive CORS origins (`*`) when `true` |
| `LOG_LEVEL` | No | `INFO` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `API_V1_PREFIX` | No | `/v1` | URL prefix for versioned API routes |
| `MAX_UPLOAD_SIZE_MB` | No | `50` | Maximum uploaded file size in megabytes |
| `MAX_PAGES_PER_JOB` | No | `200` | Maximum pages processed per OCR job |
| `SYNC_PAGE_THRESHOLD` | No | `5` | Reserved synchronous threshold hint |
| `JOB_RESULT_TTL_SECONDS` | No | `3600` | Redis TTL for extracted OCR results (job metadata TTL is `2 ×` this value) |
| `PROCESSING_TIMEOUT_SECONDS` | No | `1800` | Max seconds allowed per OCR job before aborting & refunding credits |
| `DATABASE_POOL_SIZE` | No | `3` | SQLAlchemy async pool size per replica |
| `DATABASE_MAX_OVERFLOW` | No | `2` | SQLAlchemy max overflow connections per replica |
| `REDIS_JOB_PREFIX` | No | `obliq:job:` | Redis key prefix for job status & results |
| `REDIS_RATE_PREFIX` | No | `obliq:rate:` | Redis key prefix for rate-limit buckets |
| `STARTING_CREDITS` | No | `10000` | Initial credits granted to newly registered organisations |
| `CREDITS_PER_PAGE` | No | `1` | Credits charged per processed page |
| `JWT_ALGORITHM` | No | `HS256` | JWT signing algorithm |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | No | `30` | Access JWT lifetime in minutes |
| `JWT_REFRESH_TOKEN_EXPIRE_DAYS` | No | `7` | Refresh JWT lifetime in days |
| `API_KEY_PREFIX` | No | `obliq_live_` | Prefix for customer API keys |
| `INTERNAL_KEY_PREFIX` | No | `obliq_internal_` | Prefix for credit-exempt internal keys |
| `BCRYPT_ROUNDS` | No | `12` | Cost factor for dashboard user password hashes |
| `RATE_LIMIT_REQUESTS_PER_MINUTE` | No | `60` | Per-organisation & per-key request limit (`429` with `Retry-After`) |
| `RATE_LIMIT_PAGES_PER_MINUTE` | No | `120` | Per-organisation page submission limit |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | No | `None` | Optional OTLP gRPC collector endpoint for traces & metrics |
| `OTEL_SERVICE_NAME` | No | `obliq-api` | OpenTelemetry `service.name` resource attribute |

---

## Getting a Key & Making Your First Call

### Option A: Using the Developer Dashboard UI
1. Open `/dashboard/keys` (e.g. `http://localhost:8000/dashboard/keys`).
2. Click **Sign In / Connect** in the top navigation bar, switch to **Register**, and create your workspace/organisation (new organisations automatically receive `10,000` starting credits).
3. Click **Generate New Key**, give it a name (e.g., `local-dev`), choose scopes (`ocr:read`, `ocr:write`), and click **Create Key**.
4. **Copy the full `obliq_live_...` key immediately**—it is shown only once.

### Option B: Via API (`curl`)
1. Register or log in to obtain an access JWT:
   ```bash
   curl -s -X POST http://localhost:8000/v1/auth/register \
     -H "Content-Type: application/json" \
     -d '{"organisation_name":"Acme Tax LLP","email":"dev@acme.example","password":"strong-password-123"}'
   ```
2. Create an API key using the returned `access_token`:
   ```bash
   curl -s -X POST http://localhost:8000/v1/keys \
     -H "Authorization: Bearer <ACCESS_TOKEN>" \
     -H "Content-Type: application/json" \
     -d '{"name":"cli-quickstart","scopes":["ocr:read","ocr:write"]}'
   ```

### Make Your First OCR Call
1. **Submit a document** (`202 Accepted`):
   ```bash
   curl -s -X POST http://localhost:8000/v1/jobs \
     -H "Authorization: Bearer <OBLIQ_API_KEY>" \
     -H "Idempotency-Key: invoice-001" \
     -F "file=@./tests/fixtures/golden_fixture.pdf"
   # Returns: {"id":"<job_id>","status":"queued"}
   ```
2. **Poll status** until `status` is `succeeded` or `partial`:
   ```bash
   curl -s http://localhost:8000/v1/jobs/<job_id> \
     -H "Authorization: Bearer <OBLIQ_API_KEY>"
   ```
3. **Fetch extracted text**:
   ```bash
   curl -s http://localhost:8000/v1/jobs/<job_id>/result \
     -H "Authorization: Bearer <OBLIQ_API_KEY>"
   ```

TypeScript/JavaScript developers can use the zero-dependency SDK in [`packages/client/`](packages/client/README.md) (`@obliq/client`), and full multi-language snippets are available in `/dashboard/docs`.

---

## API Reference & Limits Summary

| Method | Path | Auth | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | — | Liveness check |
| `GET` | `/ready` | — | Dependency readiness (Neon, Upstash, OCR engine) |
| `POST` | `/v1/auth/register` | — | Register organisation + owner account |
| `POST` | `/v1/auth/login` | — | Obtain access & refresh JWTs |
| `POST` | `/v1/auth/refresh` | — | Rotate refresh/access JWT pair |
| `GET` | `/v1/auth/me` | JWT | Current authenticated user profile |
| `POST` | `/v1/jobs` | API key (`ocr:write`) | Submit PDF/image (`<= 50 MB`, `<= 200 pages`) |
| `GET` | `/v1/jobs/{job_id}` | API key (`ocr:read`) | Poll job status |
| `GET` | `/v1/jobs/{job_id}/result` | API key (`ocr:read`) | Fetch page text & confidence (retained 1 hour) |
| `POST` | `/v1/keys` | JWT | Create `obliq_live_` API key |
| `GET` | `/v1/keys` | JWT | List organisation keys & prefixes |
| `POST` | `/v1/keys/{key_id}/rotate` | JWT | Zero-downtime rotation with configurable grace period |
| `POST` | `/v1/keys/{key_id}/revoke` | JWT | Immediately revoke a key |
| `GET` | `/v1/orgs/me` | JWT | Organisation profile & live credit balance |
| `GET` | `/v1/orgs/me/ledger` | JWT | Paginated append-only credit ledger |
| `GET` | `/v1/orgs/me/usage` | JWT | Paginated job usage history (metadata only) |
| `GET` | `/v1/dashboard/*` | JWT | Portal summaries, daily/hourly usage, heatmaps, breakdowns |

All errors share a single envelope: `{"error": {"code", "message", "retryable", "details", "request_id"}}`.

---

## Documentation, Runbooks & Policies

| Document | Audience | Contents |
| :--- | :--- | :--- |
| [Release Runbook](docs/runbooks/release.md) | Maintainers / Release Lead | CI gates, staging auto-deploy, production approval gate, smoke & canary verification |
| [Rollback Runbook](docs/runbooks/rollback.md) | On-Call / Maintainers | Emergency revert & HF Space rollback procedures, DB expand/contract safety |
| [Incident Runbook](docs/runbooks/incident.md) | On-Call Engineers | Symptom playbooks, dashboards, `fastapi cloud logs`, escalation SLA |
| [Secret & Key Rotation](docs/runbooks/secret-rotation.md) | Operators / Security | Rotating `obliq_live_`, `INTERNAL_KEY`, `DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`, `HF_TOKEN` |
| [Credit Operations](docs/runbooks/credit-operations.md) | Operators / Support | Manual credit grants/adjustments and balance mismatch reconciliation |
| [Data Privacy & Retention](docs/security/data-privacy-and-retention.md) | Security / Engineering / Legal | Document lifecycle, temp file cleanup, log PII redaction, TTLs, deletion, residency |
| [Environments & Secrets](docs/deployment/environments-and-secrets.md) | Infrastructure / Maintainers | Staging vs production matrix, Neon/Upstash quotas, `create_internal_key` |
| [Handover Guide](docs/deployment/handover-guide.md) | Org Admins | Setting up HF Spaces and GitHub Environments/Secrets from scratch |
| [Capacity & Scaling Plan](docs/architecture/capacity-and-scaling-plan.md) | Architecture / SRE | Memory sizing, `ProcessPoolExecutor` concurrency, Neon pool math |
| [Security Policy](SECURITY.md) | Researchers / Contributors | Vulnerability disclosure & privacy policy links |
| [Changelog](CHANGELOG.md) | All Users & Maintainers | Release history and release-notes workflow |
