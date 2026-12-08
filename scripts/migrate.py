"""Apply numbered SQL migrations atomically under a PostgreSQL advisory lock."""

import argparse
import asyncio
import hashlib
from pathlib import Path

import asyncpg

from app.core.config import get_settings

INFRA = Path(__file__).resolve().parents[1] / "infra"


async def migrate(adopt_initial: bool, seed: bool) -> None:
    dsn = get_settings().database_url.replace(
        "postgresql+asyncpg://", "postgresql://", 1
    )
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("SELECT pg_advisory_lock(14982418)")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                name TEXT PRIMARY KEY,
                checksum TEXT NOT NULL,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        for path in sorted((INFRA / "migrations").glob("[0-9]*.sql")):
            sql = path.read_text()
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            previous = await conn.fetchval(
                "SELECT checksum FROM schema_migrations WHERE name = $1", path.name
            )
            if previous:
                if previous != checksum:
                    raise RuntimeError(f"Applied migration has changed: {path.name}")
                continue
            before, begin, remainder = sql.partition("BEGIN;")
            statements, commit, after = remainder.rpartition("COMMIT;")
            if (
                not begin
                or not commit
                or after.strip()
                or any(
                    line.strip() and not line.lstrip().startswith("--")
                    for line in before.splitlines()
                )
            ):
                raise RuntimeError(f"Expected one outer BEGIN/COMMIT in {path.name}")
            async with conn.transaction():
                legacy_initial = path.name.startswith("0001_") and await conn.fetchval(
                    "SELECT to_regclass('public.sessions') IS NOT NULL"
                )
                if legacy_initial and not adopt_initial:
                    raise RuntimeError(
                        "Existing untracked schema. Verify migration 0001 was fully applied "
                        "before running with --adopt-initial."
                    )
                if not legacy_initial:
                    await conn.execute(statements)
                await conn.execute(
                    "INSERT INTO schema_migrations (name, checksum) VALUES ($1, $2)",
                    path.name,
                    checksum,
                )
            print(f"{'Adopted' if legacy_initial else 'Applied'} {path.name}")
        if seed:
            async with conn.transaction():
                await conn.execute((INFRA / "seeds" / "gurugram.sql").read_text())
            print("Seeded Gurugram.")
    finally:
        await conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adopt-initial", action="store_true")
    parser.add_argument("--seed", action="store_true")
    options = parser.parse_args()
    asyncio.run(migrate(options.adopt_initial, options.seed))
