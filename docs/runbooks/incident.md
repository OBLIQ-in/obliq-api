# Runbook: Incident Triage, Diagnostics & Escalation

## 1. Overview
Use this runbook when alerts fire, `/health` or `/ready` fail, Canary SLA checks alert, or users report API errors or latency spikes.

For immediate mitigation steps after a bad deploy, go straight to the **[Rollback Runbook](./rollback.md)**.

---

## 2. Severity & Escalation Matrix

| Severity | Definition | Response SLA | Escalation Path |
| :--- | :--- | :--- | :--- |
| **P0 (Critical)** | Complete production outage, 5xx > 5%, data/key exposure, or DB unavailable | **15 min** | Primary On-Call ➔ `@abhirajadhikary06` & `@Naman-iitm` ➔ Follow Rollback / Secret Rotation |
| **P1 (High)** | Readiness degraded, Canary latency SLA breach (> 4s/page or > 30s E2E), CER > 3%, or job timeouts | **1 hour** | Primary On-Call ➔ Check Neon / Upstash / Container logs ➔ Rollback or scale |
| **P2 (Normal)** | Non-blocking dashboard UI bug, single-tenant rate limit question, isolated credit inquiry | **Next business day** | File GitHub Issue with triage label |

---

## 3. Dashboards & Health Endpoints

Check these surfaces first to isolate which layer is failing:

1. **Liveness Probe**: `GET /health` -> expects `200 OK {"status":"ok"}`.
2. **Dependency Readiness**: `GET /ready` -> inspects:
   - `checks.database` (Neon PostgreSQL `SELECT 1`)
   - `checks.job_store` (Upstash Redis `PING`)
   - `checks.ocr_engine` (`obliq-ocr` worker availability)
3. **Developer Usage & Latency Portal**: `/dashboard/usage` -> shows request volume, time-of-day heatmap, failure rate breakdown, and average job duration.
4. **GitHub Actions Workflows**:
   - **Continuous Deployment (`cd.yml`)** -> recent deploys and smoke test results.
   - **Accuracy & Latency Canary (`canary.yml`)** -> daily golden-fixture CER & SLA checks.
5. **Managed Infrastructure Consoles**:
   - **Neon Console** (`console.neon.tech`) -> compute status, active connections (max 100 on free pooled), storage.
   - **Upstash Console** (`console.upstash.com`) -> Redis daily command quota (10,000/day free tier), memory, TLS connectivity.
   - **Hosting Platform** -> FastAPI Cloud dashboard or Hugging Face Space runtime status (`RUNNING` vs `BUILDING` vs `RUNTIME_ERROR`).

---

## 4. Reading Application Logs

All production logs are emitted in single-line structured JSON (`structlog`) with `request_id`, `job_id`, `org`, and `event`. Sensitive tokens and document contents are redacted automatically.

### FastAPI Cloud Deployments
```bash
# Tail live production logs
fastapi cloud logs --tail

# Filter logs for a specific request_id or error event
fastapi cloud logs --since 1h | grep "<request_id>"
fastapi cloud logs --since 1h | grep '"level": "error"'
```

### Hugging Face Spaces / GitHub Actions Diagnostics
- **Container logs**: Open the Space URL (`https://huggingface.co/spaces/<org>/obliq-api-production`) -> **Logs** -> **Container** tab.
- **CI / Smoke / Canary logs**:
  ```bash
  gh run list --repo OBLIQ-in/obliq-api --limit 5
  gh run view <run-id> --repo OBLIQ-in/obliq-api --log-failed
  ```

---

## 5. Symptoms & Troubleshooting Playbook

| Symptom | Likely Cause | Diagnostic Check | Immediate Mitigation |
| :--- | :--- | :--- | :--- |
| **`/ready` returns `database: false`** | Neon compute paused, pool exhausted, or `DATABASE_URL` invalid/rotated | Check Neon Console connections & `DATABASE_URL` (`-pooler` + `?sslmode=require`); inspect startup logs for asyncpg errors | Verify Neon branch is active; verify `DATABASE_URL` secret; restart Space/deployment |
| **`/ready` returns `job_store: false`** | Upstash daily command quota hit (10k/day free tier), TLS mismatch (`redis://` vs `rediss://`), or credential rotation | Check Upstash Console quota & metrics; look for Redis auth/timeout errors in logs | Upgrade Upstash quota or update `REDIS_URL` (`rediss://...`) |
| **`401 Invalid or revoked API key` on smoke/canary** | `INTERNAL_KEY` secret in GitHub doesn't match any active `ApiKey` row in target DB, or `SECRET_KEY` changed | Verify `INTERNAL_KEY` prefix matches target DB (`api_keys.key_prefix`) and `SECRET_KEY` matches across runtime & key script | Re-provision key in target DB with `scripts/create_internal_key.py` and update `INTERNAL_KEY` secret |
| **`500 processing_error` / OCR timeouts** | Corrupt/password-protected PDF, OOM kill (`Exit 137`) from oversized concurrent jobs, or worker pool stall | Check container memory & OOM logs; check `job.failed` `error_type` in JSON logs | If post-deploy regression, execute [Rollback](./rollback.md); verify memory tier ($\ge 2\text{ GiB}$ / HF 16 GiB) |
| **`429 rate_limit_exceeded` surge** | Tenant exceeding `60 req/min` or `120 pages/min` | Inspect `Retry-After` headers and `/dashboard/usage` top keys | Advise client (`@obliq/client` backs off automatically) or temporarily tune `RATE_LIMIT_*` env vars |
| **Canary Alert: `CER > 0.03` or `latency > 4.0s`** | Cold start sleep on Space, noisy host CPU contention, or `obliq-ocr` regression | Inspect `canary.yml` job logs for `per_page_s`, `e2e_s`, and `cer` values | Re-run canary after warm-up; if regression persists across runs, roll back recent `obliq-ocr` / worker changes |
| **Container restart / `/tmp` disk pressure** | Stale temp files from `SIGKILL` crashes | Check container restart logs for `startup.temp_cleanup` | Restart instance (`cleanup_orphaned_temp_files` purges files > 30m on startup) |

---

## 6. Post-Incident Checklist
1. Confirm `/health`, `/ready`, and `scripts/smoke_test.py` pass in production.
2. Check if any affected jobs left dangling credit reservations (see [Credit Operations Runbook](./credit-operations.md)).
3. Open a postmortem GitHub issue documenting root cause, timeline, customer impact, and preventive action items.
