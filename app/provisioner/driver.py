"""Docker driver for customer instances (sync SDK, called from worker threads).

Only this service may talk to Docker, and only through docker-socket-proxy
(DOCKER_HOST env). It provisions one Faoxima container per instance with
per-plan resource limits, an isolated per-instance egress network, and the
shared MariaDB via the customerdata network. It never joins `backend`.
"""
import gzip
import logging
import re
import time
from datetime import datetime, timezone

import docker
import pymysql

log = logging.getLogger("provisioner")

SLUG_RE = re.compile(r"^u-[a-f0-9]{8}$")
IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


class ProvisionError(Exception):
    pass


class DockerDriver:
    def __init__(self, docker_host: str, mariadb_host: str, mariadb_user: str,
                 mariadb_password: str, mariadb_port: int, customerdata_network: str,
                 backup_dir: str = "/backups", edge_network: str = "botsaz_edge"):
        self._docker_host = docker_host
        self._client = None
        self.edge_network = edge_network
        self.mariadb_host = mariadb_host
        self.mariadb_user = mariadb_user
        self.mariadb_password = mariadb_password
        self.mariadb_port = mariadb_port
        self.customerdata_network = customerdata_network
        self.backup_dir = backup_dir

    @property
    def client(self):
        """Lazy connect with retry: socket-proxy may start after us."""
        if self._client is None:
            last_exc = None
            for _ in range(30):
                try:
                    self._client = docker.DockerClient(base_url=self._docker_host)
                    self._client.ping()
                    break
                except Exception as exc:  # noqa: BLE001 - retry loop
                    last_exc = exc
                    self._client = None
                    time.sleep(2)
            if self._client is None:
                raise ProvisionError(f"cannot connect to Docker at {self._docker_host}: {last_exc}")
        return self._client

    # ── MariaDB admin (provisioner user) ──────────────────────────────────────
    def _maria_conn(self):
        return pymysql.connect(
            host=self.mariadb_host, port=self.mariadb_port,
            user=self.mariadb_user, password=self.mariadb_password,
            autocommit=True, connect_timeout=10,
        )

    def create_db_and_user(self, db_name: str, db_user: str, db_password: str, max_connections: int) -> None:
        if not IDENT_RE.match(db_name) or not IDENT_RE.match(db_user):
            raise ProvisionError("invalid db/user identifier")
        with self._maria_conn() as conn, conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE IF NOT EXISTS `{db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
            cur.execute(
                "CREATE USER IF NOT EXISTS %s@'%%' IDENTIFIED BY %s WITH MAX_USER_CONNECTIONS %s",
                (db_user, db_password, int(max_connections)),
            )
            cur.execute(f"GRANT ALL PRIVILEGES ON `{db_name}`.* TO %s@'%%'", (db_user,))
            cur.execute("FLUSH PRIVILEGES")

    def drop_db_and_user(self, db_name: str, db_user: str) -> None:
        if not IDENT_RE.match(db_name) or not IDENT_RE.match(db_user):
            raise ProvisionError("invalid db/user identifier")
        with self._maria_conn() as conn, conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{db_name}`")
            cur.execute("DROP USER IF EXISTS %s@'%%'", (db_user,))
            cur.execute("FLUSH PRIVILEGES")

    # ── networks ──────────────────────────────────────────────────────────────
    def _ensure_egress_network(self, slug: str) -> str:
        name = f"fx-{slug}-egress"
        try:
            self.client.networks.get(name)
        except docker.errors.NotFound:
            self.client.networks.create(name, driver="bridge")
        return name

    def _remove_network_quiet(self, name: str) -> None:
        try:
            self.client.networks.get(name).remove()
        except Exception:
            pass

    # ── lifecycle ─────────────────────────────────────────────────────────────
    def _container(self, slug: str):
        return self.client.containers.get(f"fx-{slug}")

    def provision(self, stage_cb, *, slug: str, image: str, delivery_mode: str,
                  domain: str | None, bot_token: str, admin_telegram_id: int,
                  db_name: str, db_user: str, db_password: str, max_connections: int,
                  cpu: float, mem_mb: int, pids_limit: int) -> dict:
        if not SLUG_RE.match(slug):
            raise ProvisionError(f"invalid slug {slug!r}")
        container_name = f"fx-{slug}"
        egress_net = f"fx-{slug}-egress"
        created_container = None
        try:
            stage_cb("creating_db")
            self.create_db_and_user(db_name, db_user, db_password, max_connections)

            stage_cb("starting_container")
            try:
                self.client.images.get(image)
            except docker.errors.NotFound:
                raise ProvisionError(
                    f"product image {image!r} not present on this host — "
                    f"build it first: docker build -f products/faoxima/Dockerfile.platform "
                    f"-t {image} products/faoxima"
                )
            mem_bytes = int(mem_mb) * 1024 * 1024
            env = {
                "DB_HOST": self.mariadb_host,
                "DB_NAME": db_name,
                "DB_USER": db_user,
                "DB_PASS": db_password,
                "TELEGRAM_BOT_TOKEN": bot_token,
                "TELEGRAM_ADMIN_ID": str(admin_telegram_id),
                "URL_PATH": "faoxima",
                "FAOXIMA_POLLING": "1" if delivery_mode == "polling" else "0",
                "DOMAIN": domain or "localhost",
            }
            labels = {"platform.managed": "true", "platform.instance_slug": slug}
            if delivery_mode in ("webhook", "tunnel") and domain:
                # Unique router/service names per instance (shared names collide
                # in Traefik's docker provider). Wildcard cert for the base domain
                # in webhook mode; in tunnel mode Cloudflare terminates TLS at
                # the edge and forwards plain HTTP, so no TLS labels here.
                ru = slug.replace("-", "_")
                base_domain = domain.split(".", 1)[1] if "." in domain else domain
                labels.update({
                    "traefik.enable": "true",
                    f"traefik.http.routers.fx_{ru}.rule": f"Host(`{domain}`)",
                    f"traefik.http.services.fx_{ru}.loadbalancer.server.port": "80",
                })
                if delivery_mode == "webhook":
                    labels.update({
                        f"traefik.http.routers.fx_{ru}.entrypoints": "websecure",
                        f"traefik.http.routers.fx_{ru}.tls": "true",
                        f"traefik.http.routers.fx_{ru}.tls.certresolver": "le",
                        f"traefik.http.routers.fx_{ru}.tls.domains.main": f"*.{base_domain}",
                    })
                else:  # tunnel
                    labels[f"traefik.http.routers.fx_{ru}.entrypoints"] = "web"
            created_container = self.client.containers.create(
                image, name=container_name, environment=env, labels=labels,
                mem_limit=mem_bytes,
                memswap_limit=mem_bytes,
                nano_cpus=int(float(cpu) * 1e9),
                pids_limit=int(pids_limit),
                log_config={"type": "json-file", "config": {"max-size": "10m", "max-file": "3"}},
                restart_policy={"Name": "unless-stopped"},
                cap_drop=["ALL"],
                # Needed by this image's root entrypoint/supervisor: chown+chmod
                # the app tree, write config.php, drop privileges to www-data.
                # Without DAC_OVERRIDE/FOWNER the entrypoint dies on
                # "Permission denied" writing config.php (verified locally).
                cap_add=["CHOWN", "SETUID", "SETGID", "DAC_OVERRIDE", "FOWNER"],
                security_opt=["no-new-privileges:true"],
            )
            self._ensure_egress_network(slug)
            self.client.networks.get(egress_net).connect(created_container)
            self.client.networks.get(self.customerdata_network).connect(created_container)
            if delivery_mode in ("webhook", "tunnel"):
                # Traefik reaches the instance nginx via the edge network.
                self.client.networks.get(self.edge_network).connect(created_container)
            created_container.start()

            stage_cb("waiting_health")
            deadline = time.time() + 300
            while time.time() < deadline:
                created_container.reload()
                if created_container.status == "exited":
                    tail = created_container.logs(tail=30).decode(errors="replace")
                    raise ProvisionError(f"container exited during install; logs tail:\n{tail[-1500:]}")
                code, _ = created_container.exec_run(
                    ["curl", "-fs", "http://127.0.0.1/faoxima/panel/login.php"],
                    stderr=False,
                )
                if code == 0:
                    break
                time.sleep(3)
            else:
                raise ProvisionError("instance did not become healthy within 300s (panel login check)")

            if delivery_mode in ("webhook", "tunnel") and domain:
                stage_cb("setting_webhook")
                self._setup_webhook(domain, bot_token)

            stage_cb("done")
            return {"container_id": created_container.id, "container_name": container_name}
        except Exception as exc:
            # Full cleanup on any failure (spec S3): container, network, DB.
            try:
                if created_container is not None:
                    created_container.remove(force=True)
            except Exception:
                pass
            self._remove_network_quiet(egress_net)
            try:
                self.drop_db_and_user(db_name, db_user)
            except Exception:
                pass
            if isinstance(exc, ProvisionError):
                raise
            raise ProvisionError(str(exc)) from exc

    def _setup_webhook(self, domain: str, bot_token: str) -> None:
        """Register the Telegram webhook + Faoxima Mini App menu button (best effort
        for the menu button; webhook failure is fatal for the install)."""
        import hashlib
        import json as _json
        import urllib.parse
        import urllib.request

        def tg(method: str, params: dict) -> dict:
            body = urllib.parse.urlencode(params).encode()
            req = urllib.request.Request(
                f"https://api.telegram.org/bot{bot_token}/{method}", data=body)
            with urllib.request.urlopen(req, timeout=20) as resp:
                return _json.loads(resp.read().decode())

        webhook_url = f"https://{domain}/faoxima/index.php"
        secret = hashlib.sha256(f"{bot_token}_faoxima_webhook_secret".encode()).hexdigest()
        res = tg("setWebhook", {
            "url": webhook_url, "secret_token": secret, "drop_pending_updates": "false",
        })
        if not res.get("ok"):
            raise ProvisionError(f"setWebhook failed: {res.get('description', res)}")
        info = tg("getWebhookInfo", {})
        registered = (info.get("result") or {}).get("url", "")
        if info.get("ok") and registered.rstrip("/") != webhook_url.rstrip("/"):
            raise ProvisionError(f"webhook verify mismatch: telegram reports {registered!r}")
        try:
            tg("setChatMenuButton", {
                "chat_id": "",
                "menu_button": _json.dumps({
                    "type": "web_app", "text": "مینی‌اپ",
                    "web_app": {"url": f"https://{domain}/faoxima/app/"},
                }),
            })
        except Exception as exc:  # menu button is cosmetic; webhook is the contract
            log.warning("setChatMenuButton failed for %s: %s", domain, exc)

    def stop(self, slug: str) -> None:
        self._container(slug).stop(timeout=15)

    def start(self, slug: str) -> None:
        self._container(slug).start()

    def restart(self, slug: str) -> None:
        self._container(slug).restart(timeout=15)

    def logs(self, slug: str, tail: int = 100) -> str:
        return self._container(slug).logs(tail=tail, timestamps=False).decode(errors="replace")

    def delete(self, slug: str, db_name: str, db_user: str, db_password: str, backup: bool = True) -> dict:
        backup_path = None
        try:
            container = self._container(slug)
        except docker.errors.NotFound:
            container = None
        if container is not None and backup:
            # mysqldump needs a running container: temporarily start it if the
            # user had turned the bot off before deleting.
            container.reload()
            started_here = False
            if container.status != "running":
                container.start()
                started_here = True
                deadline = time.time() + 60
                while time.time() < deadline:
                    container.reload()
                    c2, _ = container.exec_run(["curl", "-fs", "http://127.0.0.1/faoxima/panel/login.php"], stderr=False)
                    if c2 == 0:
                        break
                    time.sleep(2)
            code, out = container.exec_run(
                ["mysqldump", "-h", self.mariadb_host, f"-u{db_user}", db_name],
                environment={"MYSQL_PWD": db_password},
                stderr=False,
            )
            if code == 0 and out:
                import os
                os.makedirs(self.backup_dir, exist_ok=True)
                ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
                backup_path = f"{self.backup_dir}/{slug}-{ts}.sql.gz"
                with open(backup_path, "wb") as fh:
                    fh.write(gzip.compress(out if isinstance(out, bytes) else out.encode()))
                log.info("backup written to %s", backup_path)
            else:
                log.warning("mysqldump failed for %s (code=%s)", slug, code)
        if container is not None:
            try:
                container.remove(force=True)
            except Exception:
                pass
        self._remove_network_quiet(f"fx-{slug}-egress")
        self.drop_db_and_user(db_name, db_user)
        return {"backup_path": backup_path}
