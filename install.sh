#!/usr/bin/env bash
# Bot-Hosting Platform installer for Ubuntu 22.04/24.04.
# Installs Docker + Compose plugin, sets ufw (22/80/443), builds .env
# interactively (generating secrets when left blank), and starts the stack.
#
#   sudo bash install.sh           # interactive
#   sudo ASSUME_YES=1 bash install.sh   # non-interactive, defaults + generated secrets
set -euo pipefail

cd "$(dirname "$0")"
ASSUME_YES="${ASSUME_YES:-0}"

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Run as root: sudo bash install.sh"
command -v apt-get >/dev/null || die "apt-get not found — this installer targets Ubuntu/Debian."

# ── Docker ────────────────────────────────────────────────────────────────────
if ! command -v docker >/dev/null 2>&1; then
  info "Installing Docker Engine…"
  apt-get update -qq
  apt-get install -y -qq ca-certificates curl gnupg >/dev/null
  curl -fsSL https://get.docker.com | sh >/dev/null
fi
docker compose version >/dev/null 2>&1 || {
  warn "docker compose plugin missing; installing docker-compose-v2…"
  apt-get update -qq && apt-get install -y -qq docker-compose-v2
}
systemctl enable --now docker >/dev/null 2>&1 || service docker start
info "Docker: $(docker --version) / $(docker compose version | head -1)"

# ── Firewall: only SSH + HTTP(S) ─────────────────────────────────────────────
if command -v ufw >/dev/null 2>&1 || apt-get install -y -qq ufw >/dev/null 2>&1; then
  ufw allow 22/tcp  >/dev/null
  ufw allow 80/tcp  >/dev/null
  ufw allow 443/tcp >/dev/null
  yes | ufw enable >/dev/null 2>&1 || true
  info "ufw enabled (22/80/443 open)."
else
  warn "ufw unavailable — restrict ports in your cloud firewall instead."
fi

# ── .env ──────────────────────────────────────────────────────────────────────
rand_hex() { openssl rand -hex 24; }

prompt_env() { # name default [secret]
  local name="$1" default="$2" secret="${3:-}" value=""
  if [ "$ASSUME_YES" = "1" ]; then
    printf -v "$name" '%s' "$default"; return
  fi
  if [ -n "$secret" ]; then
    if [ -n "$default" ]; then hint="(blank = auto-generate)"; else hint="(blank = empty — paste the real value!)"; fi
    read -rsp "$name $hint: " value || true; echo
  else
    read -rp "$name [$default]: " value || true
  fi
  printf -v "$name" '%s' "${value:-$default}"
}

if [ -f .env ]; then
  info ".env already exists — leaving it untouched."
else
  info "Creating .env (Enter = default / auto-generated secret)…"
  prompt_env BASE_DOMAIN "example.com"
  prompt_env PANEL_DOMAIN "panel.${BASE_DOMAIN}"
  prompt_env ACME_EMAIL "admin@${BASE_DOMAIN}"
  prompt_env DNS_PROVIDER "cloudflare"
  prompt_env CLOUDFIRE_API_TOKEN "" secret
  [ -z "$CLOUDFIRE_API_TOKEN" ] && warn "No DNS token set — wildcard SSL will fail until CLOUDFIRE_API_TOKEN is set in .env."
  prompt_env POSTGRES_PASSWORD "$(rand_hex)" secret
  prompt_env REDIS_PASSWORD "$(rand_hex)" secret
  prompt_env MARIADB_ROOT_PASSWORD "$(rand_hex)" secret
  prompt_env MARIADB_PROVISIONER_PASSWORD "$(rand_hex)" secret
  prompt_env TELEGRAM_BOT_TOKEN "" secret
  [ -z "$TELEGRAM_BOT_TOKEN" ] && warn "No sales-bot token yet — set TELEGRAM_BOT_TOKEN in .env before starting the bot (M5)."
  prompt_env TELEGRAM_API_ID ""
  prompt_env TELEGRAM_API_HASH "" secret
  [ -z "$TELEGRAM_API_ID" ] && warn "TELEGRAM_API_ID/HASH empty — Kurigram will fail to authorize. Get them from https://my.telegram.org/apps and fill .env."
  prompt_env TELEGRAM_OWNER_IDS "123456789"
  prompt_env PROVISIONER_API_KEY "$(rand_hex)" secret
  # Fernet key: 32 random bytes, urlsafe base64.
  FIELD_ENCRYPTION_KEY="$(openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n')"
  cat > .env <<EOF
COMPOSE_PROJECT_NAME=botsaz
BASE_DOMAIN=${BASE_DOMAIN}
PANEL_DOMAIN=${PANEL_DOMAIN}
ACME_EMAIL=${ACME_EMAIL}
DNS_PROVIDER=${DNS_PROVIDER}
CLOUDFIRE_API_TOKEN=${CLOUDFIRE_API_TOKEN}
ACME_CA_SERVER=https://acme-v02.api.letsencrypt.org/directory
ACME_EAB_KID=
ACME_EAB_HMAC_KEY=
EDGE_MODE=direct
CLOUDFLARE_TUNNEL_TOKEN=
TRAEFIK_HTTP_PORT=80
TRAEFIK_HTTPS_PORT=443
POSTGRES_DB=platform
POSTGRES_USER=platform
POSTGRES_PASSWORD=${POSTGRES_PASSWORD}
REDIS_PASSWORD=${REDIS_PASSWORD}
MARIADB_ROOT_PASSWORD=${MARIADB_ROOT_PASSWORD}
MARIADB_PROVISIONER_USER=provisioner
MARIADB_PROVISIONER_PASSWORD=${MARIADB_PROVISIONER_PASSWORD}
CUSTOMER_DB_MAX_USER_CONNECTIONS=20
TELEGRAM_BOT_TOKEN=${TELEGRAM_BOT_TOKEN}
TELEGRAM_API_ID=${TELEGRAM_API_ID}
TELEGRAM_API_HASH=${TELEGRAM_API_HASH}
TELEGRAM_OWNER_IDS=${TELEGRAM_OWNER_IDS}
INSTANCE_MODE=webhook
MANUAL_CARD_NUMBER=
FIELD_ENCRYPTION_KEY=${FIELD_ENCRYPTION_KEY}
PROVISIONER_API_KEY=${PROVISIONER_API_KEY}
PRODUCT_IMAGE=botsaz/faoxima:1.3.6-57d3a74
PRODUCT_URL_PATH=faoxima
EOF
  chmod 600 .env
  info ".env written (chmod 600)."
fi

# ── Start ─────────────────────────────────────────────────────────────────────
# NOTE: never `docker compose pull` the whole project — local images
# (botsaz/app, botsaz/faoxima) don't exist on Docker Hub and pull fails.
# `up --build` pulls remote images and builds local ones as needed.
info "Building local images and starting the platform (first build takes minutes — do not Ctrl+C)…"
docker compose up -d --build || die "compose up failed — fix the error above and re-run: docker compose up -d --build"

info "Waiting a few seconds, then showing status…"
sleep 10
docker compose ps

cat <<EOF

Platform is up. Next steps:
  1. Point DNS:  A  ${BASE_DOMAIN}            -> this server
                 A  *.${BASE_DOMAIN}         -> this server (customer bots)
                 A  ${PANEL_DOMAIN:-panel.${BASE_DOMAIN}} -> this server
  2. Make sure CLOUDFIRE_API_TOKEN (or your DNS provider token) is set in .env,
     then: docker compose restart traefik   (wildcard cert via DNS-01)
  3. Verify:   curl -I https://panel.${BASE_DOMAIN:-example.com}
  Health:      docker compose ps ; docker compose logs -f traefik
EOF
