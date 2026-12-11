# Faoxima product — source provenance & GPL notes

- Upstream: https://github.com/Mmd-Amir/Faoxima (GPL-3.0, see `src/LICENSE`)
- Pinned version: tag `v1.3.6` == commit
  `57d3a74eb61192f68f0279355149e96fc93c0a54` (2026-11-27).
  The `version` file inside the repo still says `1.3.5` (upstream oversight);
  the pin is by commit hash, not by that file.
- Image tag: `botsaz/faoxima:1.3.6-57d3a74` (never `latest` in production).

## What is vendored

`src/` is a byte-identical copy of commit `57d3a74` **except**:

| Excluded | Why |
|---|---|
| `.git/` | VCS metadata; provenance is this file + the commit hash |
| `.gitignore` (upstream, 3 lines) | It would silently drop runtime files (`users.json`) from this repository; removed so the vendored tree commits completely. Root `.gitignore` governs this repo. |
| `installer/` | Interactive web installer. The platform installs headlessly instead (config templating → `php table.php` → setWebhook by the provisioner). Upstream `config.php` removes this directory itself after install (`lib/InstallerCleanup.php`); shipping it would only add attack surface. The full upstream tree remains available at the URL above. |

No upstream file was modified. All platform-specific behaviour lives outside
`src/` and is applied at image build / container start:

| File | Purpose |
|---|---|
| `Dockerfile.platform` | Product image: upstream php:8.2.35-fpm base + `intl`/`sodium` extensions upstream's README requires but its Dockerfile omits |
| `platform/entrypoint.sh` | Idempotent bootstrap: template `config.php` from env (upstream `docker/php-entrypoint-configure.php`), wait for DB, run `table.php` migrations (2 passes, verified), install every-minute cron for www-data, exec supervisor |
| `platform/nginx.conf` | Single-container nginx, adapted from upstream `docker/nginx/bot.conf.template` (`URL_PATH=faoxima` fixed) + platform hardening: `/faoxima/table.php` denied from the web (migrations run via `docker exec` only) |
| `platform/php-pool.conf` | php-fpm pool (based on upstream `docker/php/pool.d/www.conf`, loopback only) |
| `platform/php-faoxima.ini` | Byte-identical copy of upstream `docker/php/conf.d/faoxima.ini` |
| `platform/supervisord.conf` | Runs cron + php-fpm + nginx in the one instance container |
| `platform/wait-db.php` | Waits until MariaDB accepts the instance credentials |
| `platform/verify-install.php` | Verifies schema + seeded administrator after migrations |
| `platform/poller.php` | No-domain delivery mode (`FAOXIMA_POLLING=1`): long-polls `getUpdates` and replays each update to local `index.php` with the WebhookAuth secret header; calls `deleteWebhook` first. Exits immediately in webhook mode |

If a future change must touch upstream code itself, it will be kept as a
separate patch file (repository `patches/` directory) applied on top of a
pristine vendor copy — never edited in place here.

## GPL compliance

We sell a hosted service, not the Faoxima source. The corresponding source
of the exact build above is available at the upstream URL and, on customer
request, from us. The license text ships inside the image at
`/var/www/faoxima/LICENSE`.
