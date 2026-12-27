# migrations

Ordered, immutable SQL schema migrations run exclusively as **`rag_admin`** (never `rag_app`).

## Apply Migrations

```bash
set -a && source .env && set +a
uv run python migrations/run.py
```

## Guarantees
- **Idempotent**: tracks applied filenames in `schema_migrations`.
- **Immutable**: stores SHA-256 checksum per file and fails loudly if an applied migration is edited.
- **Serialized**: acquires a Postgres advisory lock so two deploys cannot race.
- **Atomic**: each SQL file runs inside its own transaction.
- **RLS-enforced**: all 6 tenant tables enable + force Row-Level Security with fail-closed `USING` + `WITH CHECK` policies.
- **Least-privilege app role**: `rag_app` cannot mutate `tenants` and cannot update or delete `audit_events`.
