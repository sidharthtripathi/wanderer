# Database migrations

Run `make migrate` after starting the local PostGIS database. The migration
runner serializes concurrent migrations, records their checksums, and applies
each numbered file in a transaction. Use `make seed` to additionally load the
optional Gurugram catalogue.

PostgreSQL rejected the original `0001_initial_schema.sql` because its points index
used `NOW()` in a predicate. The failed transaction rolled back. A fresh database
can run the corrected migration directly. If you manually repaired and applied the
original migration, verify that it was fully applied and adopt it once:

```sh
cd backend/ai-orchestrator
PYTHONPATH=. uv run --locked python ../../scripts/migrate.py --adopt-initial
```

Keep applied migration files intact and add a numbered file for schema changes.
