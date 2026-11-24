# Advisor24 release migrations

Release migrations are append-only files named `YYYYMMDD_HHMM_description.sql`.
The first non-empty line must be:

```sql
-- advisor24: additive
```

The release runner applies only reviewed additive migrations, one file per
transaction, under a PostgreSQL advisory lock. Destructive, unknown, or
unreviewed changes stop the release before the active service is stopped.
Database restore is never automatic. Use an isolated PostgreSQL rehearsal
before approving a migration or a schema-changing rollback.
