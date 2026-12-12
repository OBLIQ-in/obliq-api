# Runbook: Credit Operations & Balance Reconciliation

## 1. Credit Model Overview

Credits in `obliq-api` are scoped to an **Organisation** (`organisations.id`) and governed by [`src/obliq_api/services/credits.py`](../../src/obliq_api/services/credits.py):

- **Starting Grant**: New organisations receive `10,000` credits (`STARTING_CREDITS`) recorded as `entry_type = 'grant'`, `reference_type = 'signup'`.
- **Pricing**: `1 credit = 1 page` (`CREDITS_PER_PAGE=1`).
- **Two-Phase Job Billing**:
  1. **`reserve`**: On `POST /v1/jobs`, estimated credits (`max(1, min(size // 40_000, MAX_PAGES_PER_JOB))`) are atomically deducted from `organisations.credit_balance` and recorded as a negative `reserve` entry in `credit_ledger`. Supports `Idempotency-Key`.
  2. **`settle` / `refund`**: After OCR completes, actual pages are reconciled:
     - `actual == reserved`: inserts a `0`-amount `settle` audit entry.
     - `actual < reserved`: refunds the difference (`entry_type = 'refund'`, positive `amount`).
     - `actual > reserved`: charges the difference (`entry_type = 'settle'`, negative `amount`).
     - **Failure / Timeout**: full reserved amount is returned (`entry_type = 'refund'`, positive `amount`).
- **Internal Keys**: Keys with `is_internal = true` (`obliq_internal_...`) bypass credit checks and ledger entries (`0` credits charged).
- **Source of Truth**: `credit_ledger` is **append-only**. `organisations.credit_balance` is a materialized running balance kept in sync inside atomic DB transactions.

> [!CAUTION]
> **NEVER** modify `organisations.credit_balance` without inserting a matching row in `credit_ledger` in the same SQL transaction, and **never** `UPDATE` or `DELETE` existing `credit_ledger` rows.

---

## 2. How to Grant or Adjust Credits

All manual grants (e.g., paid top-ups, enterprise trial extensions, support goodwill refunds) must execute inside a **single PostgreSQL transaction** against the target environment (`DATABASE_URL`).

### Step 1: Identify the Organisation
```sql
SELECT id, name, slug, credit_balance, status
FROM organisations
WHERE id = '<organisation_uuid>';
-- or search by user email:
-- SELECT o.id, o.name, o.credit_balance FROM organisations o JOIN users u ON u.organisation_id = o.id WHERE u.email = 'user@example.com';
```

### Step 2: Apply Grant or Adjustment Atomically
Replace `<organisation_uuid>`, `<delta_amount>` (positive integer to add credits, negative integer to deduct), `<ticket_or_invoice_id>`, and `<operator_note>`:

```sql
BEGIN;

WITH updated AS (
    UPDATE organisations
    SET credit_balance = credit_balance + <delta_amount>,
        updated_at = NOW()
    WHERE id = '<organisation_uuid>'
      AND credit_balance + <delta_amount> >= 0
    RETURNING id, credit_balance
)
INSERT INTO credit_ledger (
    id,
    organisation_id,
    entry_type,
    amount,
    balance_after,
    reference_type,
    reference_id,
    metadata,
    created_at
)
SELECT
    gen_random_uuid(),
    updated.id,
    'grant',                -- use 'grant' for top-ups/bonuses, 'adjustment' for corrections
    <delta_amount>,
    updated.credit_balance,
    'manual_ops',
    '<ticket_or_invoice_id>',
    jsonb_build_object('reason', '<operator_note>'),
    NOW()
FROM updated;

-- Verify the affected row before committing!
SELECT credit_balance FROM organisations WHERE id = '<organisation_uuid>';

COMMIT;
```

*(If `SELECT credit_balance` returned no rows because `credit_balance + delta_amount < 0`, run `ROLLBACK;` and verify the organisation's current balance.)*

---

## 3. Handling a Balance Mismatch Alert

Because `credit_ledger` is append-only, the mathematical invariant for every organisation is:

$$\text{organisations.credit\_balance} == \sum \text{credit\_ledger.amount}$$

### Step 1: Detect Mismatched Organisations
Run this read-only audit query in Neon:
```sql
SELECT
    o.id AS organisation_id,
    o.name,
    o.credit_balance AS stored_balance,
    COALESCE(SUM(l.amount), 0) AS ledger_sum,
    o.credit_balance - COALESCE(SUM(l.amount), 0) AS drift
FROM organisations o
LEFT JOIN credit_ledger l ON l.organisation_id = o.id
GROUP BY o.id, o.name, o.credit_balance
HAVING o.credit_balance <> COALESCE(SUM(l.amount), 0);
```

### Step 2: Check for Orphaned `reserve` Entries (Crashed / OOM Jobs)
If a container was killed mid-job (e.g., `SIGKILL` / OOM) after `POST /v1/jobs` committed a `reserve` entry but before `_process_job` settled or refunded it, the ledger and balance match each other, **but a user was charged for a job that never finished**:

```sql
-- Find job reservations older than 1 hour with no corresponding settle/refund
SELECT r.organisation_id, r.reference_id AS job_id, r.amount, r.created_at
FROM credit_ledger r
WHERE r.entry_type = 'reserve'
  AND r.created_at < NOW() - INTERVAL '1 hour'
  AND NOT EXISTS (
      SELECT 1
      FROM credit_ledger c
      WHERE c.organisation_id = r.organisation_id
        AND c.reference_id = r.reference_id
        AND c.entry_type IN ('settle', 'refund')
  )
ORDER BY r.created_at DESC;
```

Cross-check those `job_id`s in `usage_records`: if no `succeeded`/`partial` `UsageRecord` exists for that `job_id`, refund `ABS(r.amount)` to the organisation using Section 2 with `entry_type = 'refund'`, `reference_type = 'job'`, and `reference_id = '<job_id>'`.

### Step 3: Reconcile True Balance vs Ledger Drift (`drift != 0`)
1. Inspect the organisation's recent ledger entries (`ORDER BY created_at DESC LIMIT 50`) to determine whether a manual SQL edit bypassed `credit_ledger` or a double-refund occurred.
2. **Never edit past ledger rows.** Instead:
   - If `credit_ledger` sum is authoritative and `organisations.credit_balance` drifted, update `organisations.credit_balance = ledger_sum` in a transaction after documenting the root cause.
   - If an external system credited/debited `credit_balance` without a ledger entry, insert a compensating `adjustment` entry in `credit_ledger` so both match.
3. Re-run the Step 1 audit query and confirm **0 rows** are returned.
