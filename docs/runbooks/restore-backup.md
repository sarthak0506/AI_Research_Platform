# Runbook: back up and restore

`make backup` writes a PostgreSQL dump and a Valkey snapshot of a **running** stack into
`backups/<UTC time>/` (git-ignored, folder mode 700, with a `SHA256SUMS` file). Passwords never
leave the containers.

```bash
make backup                          # dev stack (project researchos)
make backup PROJECT=researchos-prod  # prod-like stack
```

Backups hold everything: users (password hashes), research, reports, memory and cache. Keep them
private and off shared drives.

## What is not in a backup

- **The model cache** (`hf-cache`): `make up` downloads it again.
- **Generated exports** (`exports`): PDF and DOCX files are re-rendered on demand.
- **Langfuse, Prometheus and Grafana data**: observability data is disposable here.
- **`.env`**: keep your own copy. A restored database needs the **same** `POSTGRES_*_PASSWORD`
  values only if you restore into the old volume. A fresh volume takes the passwords from `.env`
  when it is initialised (step 2).

## Restore into an empty stack

Verified on 2026-12-16 with throw-away containers (same images, same init script and Valkey
config, no network): 23 tables restored with identical row counts, owned by `app_migrator`, at
migration 0011; 3,992 Valkey keys restored and written to the append-only files. The commands
below apply the same steps to the stack's own volumes. They were **not** run against your live
volumes, because that would erase them.

1. **Check the files.**

   ```bash
   cd backups/<time> && sha256sum -c SHA256SUMS && cd -
   ```

2. **Stop the stack and delete its data volumes.** This erases the current database: be sure the
   backup is the one you want.

   ```bash
   make down
   docker volume rm researchos_pg-data researchos_valkey-data
   ```

   Then start only the datastores. Postgres runs its init script on the empty volume (roles,
   schemas, extension).

   ```bash
   docker compose --profile core up -d --wait postgres valkey
   ```

3. **Restore PostgreSQL.** `--clean --if-exists` replaces what the init script created with the
   dumped objects and their grants. The command needs no password: it runs inside the container.

   ```bash
   docker cp backups/<time>/postgres.dump researchos-postgres-1:/tmp/postgres.dump
   docker exec researchos-postgres-1 sh -c \
     'pg_restore --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --clean --if-exists --exit-on-error /tmp/postgres.dump && rm /tmp/postgres.dump'
   ```

4. **Restore Valkey.** Append-only mode is on (`infrastructure/valkey/valkey.conf`). Valkey
   ignores an RDB file while that mode is on. So load the snapshot with the mode off, then turn it
   back on while running: that writes the loaded data to the append-only files.

   ```bash
   docker compose stop valkey
   docker run --rm -v researchos_valkey-data:/data -v "$PWD/backups/<time>:/restore:ro" \
     --entrypoint sh valkey/valkey:9.2-alpine -c 'cp /restore/valkey.rdb /data/dump.rdb && chown valkey:valkey /data/dump.rdb'
   docker compose run -d --name researchos-valkey-restore --no-deps valkey sh -c \
     'exec docker-entrypoint.sh valkey-server /usr/local/etc/valkey/valkey.conf --requirepass "$VALKEY_PASSWORD" --appendonly no'
   ```

   Wait a few seconds, then turn append-only mode on, stop this one-off container and start the
   normal one:

   ```bash
   docker exec researchos-valkey-restore sh -c 'REDISCLI_AUTH="$VALKEY_PASSWORD" valkey-cli config set appendonly yes'
   docker stop researchos-valkey-restore && docker rm researchos-valkey-restore
   ```

   The Valkey data is a queue, short-term memory and rate-limit windows. If you do not need it,
   skip this step: the stack works with an empty Valkey, and runs that were queued at backup time
   can be resumed from the UI.

5. **Start everything and check it.**

   ```bash
   make up
   make smoke
   ```

   Then sign in and open a few past reports.

## Prod-like stack

The same steps apply with project `researchos-prod`. Its volumes are named
`researchos-prod_pg-data` and `researchos-prod_valkey-data`, and the containers are named
`researchos-prod-*`. Start it with `make up-prod`, not `make up`.
