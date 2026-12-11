#!/usr/bin/env bash
# Runs once on first MariaDB init (docker-entrypoint-initdb.d).
# Creates the provisioner DB user: the ONLY account besides root allowed to
# CREATE/DROP customer databases and users. It never connects from customer
# containers; customer instances authenticate as their own per-instance user.
# Passwords come from env and must be SQL-safe (install.sh generates hex).
set -euo pipefail

user="${MARIADB_PROVISIONER_USER:-provisioner}"
pass="${MARIADB_PROVISIONER_PASSWORD:-}"

if [ -z "$pass" ]; then
  echo "[init] MARIADB_PROVISIONER_PASSWORD is empty — skipping provisioner user" >&2
  exit 0
fi

mariadb -uroot -p"${MARIADB_ROOT_PASSWORD}" <<SQL
CREATE USER IF NOT EXISTS '${user}'@'%' IDENTIFIED BY '${pass}';
ALTER USER '${user}'@'%' IDENTIFIED BY '${pass}';
GRANT ALL PRIVILEGES ON *.* TO '${user}'@'%' WITH GRANT OPTION;
FLUSH PRIVILEGES;
SQL
echo "[init] provisioner DB user '${user}' ready"
