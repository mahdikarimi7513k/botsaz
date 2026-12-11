#!/bin/sh
# Platform entrypoint for one Faoxima customer instance.
# Idempotent on every start (first boot = install, restarts = no-op,
# container recreate on the same volume = re-verify only):
#   1. template config.php from env (upstream configure script)
#   2. wait for MariaDB, run table.php migrations (2 passes, verified)
#   3. install the every-minute cron line for www-data (merged, not destructive)
#   4. exec supervisor (cron + php-fpm + nginx)
# Webhook registration (setWebhook) is deliberately NOT done here: the
# provisioner does it after health passes (spec §8), so failure handling and
# rollback live in one place.
set -eu

APP_DIR="/var/www/faoxima"
cd "$APP_DIR"
export FAOXIMA_DOCKER_ENV=1
export URL_PATH="${URL_PATH:-faoxima}"

fail() { echo "[platform-entrypoint] FATAL: $*" >&2; exit 1; }

# Required env (set by the provisioner per instance). Values are never echoed.
for v in DB_HOST DB_NAME DB_USER DB_PASS TELEGRAM_BOT_TOKEN TELEGRAM_ADMIN_ID; do
  eval "val=\${$v:-}"
  [ -n "$val" ] || fail "required env $v is empty"
done
# DOMAIN is only required in webhook mode. In polling mode (FAOXIMA_POLLING=1)
# there is no public URL at all; Faoxima still wants a domainhosts value for
# its internal links/cron URL building, so fall back to localhost.
if [ "${FAOXIMA_POLLING:-0}" != "1" ]; then
  [ -n "${DOMAIN:-}" ] || fail "required env DOMAIN is empty (webhook mode)"
else
  export DOMAIN="${DOMAIN:-localhost}"
  echo "[platform-entrypoint] polling mode: no public domain/webhook (updates via getUpdates -> 127.0.0.1)"
fi

mkdir -p "$APP_DIR/cron" "$APP_DIR/cronbot/.runtime" "$APP_DIR/logs" \
         "$APP_DIR/storage/cache" "$APP_DIR/storage/private"

# 1) Template config.php only while it is still the shipped empty template.
if grep -qE '^\$dbname[[:space:]]*=[[:space:]]*'"''"';' "$APP_DIR/config.php"; then
  echo "[platform-entrypoint] templating config.php from environment..."
  php "$APP_DIR/docker/php-entrypoint-configure.php" \
    || fail "config.php templating failed"
fi

# 2) Ownership/permissions (upstream entrypoint does the same dance).
chown -R www-data:www-data "$APP_DIR" 2>/dev/null || true
find "$APP_DIR" -type d -exec chmod 775 {} + 2>/dev/null || true
find "$APP_DIR" -type f -exec chmod 664 {} + 2>/dev/null || true
[ -f "$APP_DIR/config.php" ] && chmod 600 "$APP_DIR/config.php"
[ -d "$APP_DIR/storage/private" ] && chmod 700 "$APP_DIR/storage/private"

# 3) Database: wait, migrate (idempotent), verify. table.php also seeds the
#    administrator row from $adminnumber on first creation of `admin`.
php /usr/local/bin/platform-wait-db.php || fail "database unreachable"
if php /usr/local/bin/platform-verify.php >/dev/null 2>&1; then
  echo "[platform-entrypoint] schema already present — skipping migration passes"
else
  pass=0
  while [ "$pass" -lt 2 ]; do
    pass=$((pass + 1))
    echo "[platform-entrypoint] running table.php migrations (pass $pass)..."
    php "$APP_DIR/table.php" >> "$APP_DIR/logs/platform-migrate.log" 2>&1 || true
    if php /usr/local/bin/platform-verify.php; then
      break
    fi
    [ "$pass" -eq 2 ] && fail "schema verification failed after 2 migration passes (see logs/platform-migrate.log)"
    sleep 2
  done
fi

# 4) Cron: every minute run the Dispatcher in CLI mode as www-data.
#    Merged with any existing crontab (the Faoxima panel may add its own
#    curl-based line later; the Dispatcher flock prevents overlap).
# Absolute php path: cron runs with a minimal PATH that lacks /usr/local/bin.
CRON_LINE="* * * * * /usr/local/bin/php /var/www/faoxima/cron/cron.php >> /var/www/faoxima/logs/cron.log 2>&1"
tmpcron="$(mktemp)"
crontab -u www-data -l 2>/dev/null | grep -vF 'cron/cron.php' > "$tmpcron" || true
printf '%s\n' "$CRON_LINE" >> "$tmpcron"
crontab -u www-data "$tmpcron"
rm -f "$tmpcron"
echo "[platform-entrypoint] cron installed for www-data (every minute)"

# 5) Runtime.
exec /usr/bin/supervisord -c /etc/supervisor/supervisord.conf
