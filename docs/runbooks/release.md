# Runbook: Release Process (Staging ➔ Approval ➔ Production)

## 1. Overview
Releases in `obliq-api` flow automatically from `main` through a two-stage pipeline defined in [`.github/workflows/cd.yml`](../../.github/workflows/cd.yml):

1. **Pull Request & CI Gate** (`ci.yml`)
2. **Merge to `main`** (Conventional Commit title)
3. **Staging Deploy & Smoke Verification** (automatic)
4. **Production Approval Gate** (manual reviewer sign-off)
5. **Production Deploy & Smoke Verification**
6. **Release Notes & Post-Release Verification**

---

## 2. Pre-Merge Requirements (CI Gate)

Before merging any Pull Request into `main`, verify all CI workflows pass on the PR:
- **Lint & Format (`Ruff`)**: `ruff check .` and `ruff format --check .`
- **Type Check (`mypy`)**: `mypy src`
- **Unit & Contract Tests (`pytest`)**: All tests pass with $\ge 60\%$ branch coverage (`pytest --cov=obliq_api`)
- **Clean Install Check**: Package builds and `obliq_ocr`, `fitz`, `onnxruntime` import cleanly
- **Security Scans**: `gitleaks` (no leaked secrets), `pip-audit`, CodeQL, Dependency Review
- **Conventional Commit PR Title**: Validated by `pr-title.yml` (e.g., `feat(api): ...`, `fix(ocr): ...`, `docs: ...`)
- **Migration Safety Check**: If `alembic/versions/` was modified, confirm migrations follow the **expand/contract** pattern so staging/production remain backward-compatible during rollout.

---

## 3. Merge & Automatic Staging Deployment

1. Squash-merge the approved PR into `main` on `OBLIQ-in/obliq-api` (or sync fork `main` if deploying from a fork).
2. Merging to `main` triggers **Continuous Deployment (`cd.yml`)**:
   - **Step 1 (`test`)**: Re-runs full `pytest tests -v`.
   - **Step 2 (`deploy-staging`)**: Runs `alembic upgrade head` against the Staging Neon `DATABASE_URL` and pushes `main` to the Staging Hugging Face Space (`HF_SPACE_STAGING`).
   - **Step 3 (`smoke-staging`)**: Waits for the Space runtime stage to report `RUNNING`, then runs:
     ```bash
     python scripts/smoke_test.py --base-url "$TARGET_URL" --api-key "$INTERNAL_KEY" --timeout 90.0
     ```
     This validates `/health`, `/ready` (DB + Redis + OCR engine), and an end-to-end PDF OCR submission/poll/result round-trip.

### Verify Staging Manually (when needed)
- Check UI portals: `/dashboard/keys`, `/dashboard/usage`, `/dashboard/docs`
- Check OpenAPI docs (enabled in staging): `<staging-url>/docs`
- Run accuracy/latency canary manually if OCR logic changed:
  ```bash
  python scripts/canary.py --base-url <staging-url> --api-key $INTERNAL_KEY
  ```

---

## 4. Production Approval Gate

After `smoke-staging` passes, the `deploy-production` job pauses awaiting manual approval in the **`production` GitHub Environment**:
1. Open the active **Continuous Deployment** run in GitHub Actions (`Actions -> Continuous Deployment`).
2. Inspect the `smoke-staging` output and confirm `/health`, `/ready`, and E2E OCR passed.
3. Click **Review deployments**, select **`production`**, add a brief release note (e.g., `Verified on staging; approving vX.Y.Z`), and click **Approve and deploy**.
   - **Required reviewers**: `@abhirajadhikary06` or `@Naman-iitm` (1 approval required).

---

## 5. Production Deployment & Post-Release Verification

Once approved:
1. **`deploy-production`** runs `alembic upgrade head` against the Production Neon database and pushes `main` to `HF_SPACE_PRODUCTION` (or deploys via FastAPI Cloud if enabled).
2. **`smoke-production`** polls the Space API until `RUNNING`, then runs `scripts/smoke_test.py` against production.
3. **Post-release checks**:
   - Confirm `GET https://<prod-url>/health` returns `{"status":"ok","version":"..."}`.
   - Confirm `GET https://<prod-url>/ready` returns `status: "ok"` with all checks `true`.
   - Confirm `/dashboard/keys` loads cleanly (note: `/docs` and `/redoc` are intentionally disabled in production when `APP_ENV=production`).
   - Monitor canary SLA checks (`canary.yml`) and structured logs (`incident.md`) for 15 minutes after release.

If any production check fails, execute [Rollback Runbook](./rollback.md) immediately.

---

## 6. Release Notes & Tagging Process

See [`CHANGELOG.md`](../../CHANGELOG.md) for the release notes workflow:
1. Add user-facing changes under `[Unreleased]` in `CHANGELOG.md` as PRs merge (`Added`, `Changed`, `Fixed`, `Security`, `Deprecated`, `Removed`).
2. When cutting a versioned release (e.g., `0.2.0`):
   - Bump `version` in `pyproject.toml`, `src/obliq_api/main.py`, and `src/obliq_api/schemas/common.py`.
   - Move `[Unreleased]` items in `CHANGELOG.md` under `## [X.Y.Z] - YYYY-MM-DD`.
   - Tag the verified `main` commit (`git tag -a vX.Y.Z -m "Release vX.Y.Z" && git push origin vX.Y.Z`) and publish a GitHub Release copying that changelog section.
