# Runbook: Secret, Token & API Key Rotation

## 1. Secret Inventory & Blast Radius

| Credential | Where Stored | What It Protects | Rotation Impact |
| :--- | :--- | :--- | :--- |
| **Customer API Keys (`obliq_live_...`)** | Client apps / Next.js env (`OBLIQ_API_KEY`); only prefix + BLAKE2b hash in Neon `api_keys` | `/v1/jobs*` endpoints | **Zero downtime** using `POST /v1/keys/{id}/rotate` with `grace_period_hours` |
| **Internal Service Key (`obliq_internal_...`)** | GitHub Environment (`INTERNAL_KEY`), `obliq-in-app` server env | Automated smoke tests, canary SLA checks, internal calls | **Zero downtime** when provisioning replacement key before revoking old key |
| **`SECRET_KEY`** | Runtime Platform Secrets (HF Space / FastAPI Cloud) | Signs JWT access/refresh tokens **AND** serves as the BLAKE2b HMAC key for `api_keys.key_hash` | **HIGH BLAST RADIUS**: Rotating `SECRET_KEY` invalidates **all** active JWTs AND prevents verification of **all** existing API keys! |
| **`DATABASE_URL`** | Runtime Platform Secrets + GitHub Actions Secrets | Neon PostgreSQL credentials | Brief connection reset on app restart |
| **`REDIS_URL`** | Runtime Platform Secrets | Upstash Redis credentials | Brief job-store reconnect; active results remain if same DB |
| **`HF_TOKEN`** | GitHub Actions Repository Secrets | Push builds to Hugging Face Spaces | None to running traffic |
| **`ALERT_WEBHOOK_URL`** | GitHub Actions Repository Secrets | Slack/Discord webhook for `canary.yml` | None to running traffic |

---

## 2. Rotating Customer API Keys (`obliq_live_...`) — Zero Downtime

Customers (and internal platform operators acting on a tenant workspace) can rotate keys via the Dashboard UI (`/dashboard/keys` -> **Rotate**) or API:

1. **Issue replacement key with grace period** (default 24 hours, max 168 hours):
   ```bash
   curl -X POST https://<api-url>/v1/keys/<old_key_id>/rotate \
     -H "Authorization: Bearer <ACCESS_JWT>" \
     -H "Content-Type: application/json" \
     -d '{"grace_period_hours": 24}'
   ```
   - The response returns the new plaintext `key` once.
   - The old key transitions to `status="expiring"` and remains valid until `expires_at`.
2. **Deploy the new key** to the consuming application's secret manager (e.g., Vercel / Next.js env vars) and restart/redeploy the client.
3. **Revoke early** (optional, once cutover is verified, or immediately on suspected compromise using `"grace_period_hours": 0`):
   ```bash
   curl -X POST https://<api-url>/v1/keys/<old_key_id>/revoke \
     -H "Authorization: Bearer <ACCESS_JWT>"
   ```

---

## 3. Rotating `INTERNAL_KEY` (Smoke Tests, Canary & `obliq-in-app`)

**Important**: Setting `INTERNAL_KEY` in GitHub Secrets alone does **not** create a key in PostgreSQL. Always provision the key against the target environment's database first.

1. Generate the new internal key against the **target environment's** `DATABASE_URL` and `SECRET_KEY`:
   ```bash
   DATABASE_URL="<target-database-url>" \
   SECRET_KEY="<target-secret-key>" \
   PYTHONPATH=src \
   python -m scripts.create_internal_key --org-id <organisation-uuid> --name "smoke-canary-v2"
   ```
2. Copy the printed `obliq_internal_...` value and update the `INTERNAL_KEY` secret in:
   - GitHub **Environment Secrets** (`staging` or `production`) for CI/CD smoke tests and `canary.yml`
   - Any consumer services (`obliq-in-app`)
3. Verify using the smoke test script or manual workflow dispatch:
   ```bash
   python scripts/smoke_test.py --base-url https://<target-url> --api-key "<new-internal-key>"
   ```
4. Revoke the superseded internal key in PostgreSQL (`UPDATE api_keys SET status = 'revoked', revoked_at = NOW() WHERE id = '<old-key-id>';`).

---

## 4. Rotating `DATABASE_URL` (Neon PostgreSQL)

1. In **Neon Console** (`console.neon.tech`), reset the database role password (or create a new role) for the target branch (`staging` or `production`).
2. Construct the updated **pooled** URL keeping `postgresql+asyncpg://` and `?sslmode=require`:
   `postgresql+asyncpg://<user>:<new_password>@<ep-pooler>.<region>.aws.neon.tech/<dbname>?sslmode=require`
3. Update `DATABASE_URL` in:
   - Target Hosting Environment Secrets (Hugging Face Space Settings ➔ Variables and secrets, or FastAPI Cloud env)
   - Target GitHub Environment Secret (`staging` / `production`) for Alembic migrations in `cd.yml`
4. Restart the application container and verify `GET /ready` shows `"database": true`.

---

## 5. Rotating `REDIS_URL` (Upstash Redis)

1. In **Upstash Console** (`console.upstash.com`), reset the Redis password or rotate credentials for the target environment.
2. Copy the updated TLS URL (`rediss://default:<new_password>@<endpoint>.upstash.io:6379`).
3. Update `REDIS_URL` in the target Hosting Environment Secrets.
4. Restart the application container and verify `GET /ready` shows `"job_store": true`.

---

## 6. Rotating `SECRET_KEY` (Emergency or Planned Maintenance)

> [!CAUTION]
> Because `src/obliq_api/auth/keys.py` hashes API keys using `blake2b(key, key=settings.secret_key.encode("utf-8")[:64])`, changing `SECRET_KEY` immediately invalidates **both** active JWT sessions **and** all existing API keys in that environment's database!

Only rotate `SECRET_KEY` during a planned maintenance window or suspected platform-wide secret compromise:
1. Generate a new 64-character hex secret:
   ```bash
   python -c "import secrets; print(secrets.token_hex(32))"
   ```
2. Update `SECRET_KEY` in the target environment's Hosting Secrets and trigger a restart.
3. Re-provision `INTERNAL_KEY` in that environment using `scripts/create_internal_key.py` with the new `SECRET_KEY` and update GitHub Environment Secrets (`INTERNAL_KEY`).
4. Notify active dashboard/API customers to sign back in (`/v1/auth/login`) and generate new `obliq_live_` keys.
5. Run `scripts/smoke_test.py` to confirm health, readiness, and OCR execution succeed.

---

## 7. Rotating `HF_TOKEN` & `ALERT_WEBHOOK_URL`

- **`HF_TOKEN`**: Generate a new fine-grained or Write token at `huggingface.co/settings/tokens`, update `HF_TOKEN` in GitHub Repository/Environment Secrets, trigger a `cd.yml` `workflow_dispatch` (or verify on next deploy), then revoke the old token in Hugging Face.
- **`ALERT_WEBHOOK_URL`**: Generate a new webhook in Slack/Discord, update `ALERT_WEBHOOK_URL` in GitHub Secrets, run `canary.yml` manually to confirm delivery, and delete the old webhook.
