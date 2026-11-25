#!/bin/sh
# B12 chaos (tests/chaos/_faults.py): the role and the pg_hba line the synchronous replica connects with.
# Dev/test only: the password is the test containers' own.
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -c \
  "CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD 'drop'"
echo "host replication replicator all scram-sha-256" >> "$PGDATA/pg_hba.conf"
