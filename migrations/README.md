# Database Migrations

Ordered SQL migrations are applied as `rag_admin`, the schema owner. The runner is [`run.sh`](run.sh).

## Apply Migrations

From the repository root, with `.env` present or `DATABASE_URL_ADMIN` exported:

```bash
bash migrations/run.sh
```

The script loads `.env` when it exists and requires `DATABASE_URL_ADMIN` to be set. In Docker, the migration service passes that variable directly, so a host `.env` file is not needed inside the container. `make up` runs the migration service before seeding the local development tenant and starting the application.

The runner creates `schema_migrations`, applies unapplied files in filename order, and stops on the first `psql` error. Each SQL migration records its own version in `schema_migrations` in the same transaction as its schema changes. Re-running the script skips versions already recorded.

## Operational Notes

- Keep applied SQL migrations immutable. The runner tracks versions but does not calculate checksums or detect edits to previously applied files.
- The runner does not acquire an advisory lock. Run migrations as a single deployment job; do not start concurrent migration runners.
- Use `rag_admin` for migrations. The runtime `rag_app` role is least-privileged and subject to row-level security.
- To inspect applied versions:

  ```bash
  docker compose --env-file .env -f infra/docker/docker-compose.yml exec postgres \
    psql -U postgres -d rag_platform -c \
    "SELECT version, applied_at FROM schema_migrations ORDER BY version;"
  ```
