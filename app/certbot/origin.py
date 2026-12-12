"""Issue/renew a Cloudflare Origin CA wildcard certificate via the CF API.

Why Origin CA: the server may not reach Let's Encrypt at all (observed:
"no route to host" from containers), while api.cloudflare.com IS reachable.
Origin certs are free, valid 15 years, and pair with Cloudflare proxying
(orange records): the edge presents a public cert, Traefik presents this
origin cert to the edge (SSL mode Full Strict). No ACME, no VESSL, no
external account. Token permissions needed: Zone -> DNS -> Edit,
Zone -> Zone -> Read, Zone -> SSL and Certificates -> Edit.

Writes CERTS_DIR/fullchain.pem + privkey.pem atomically. Existing cert with
>30 days left is kept (idempotent). Run once, or --loop (daily check).
"""
import argparse
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from cryptography import x509
from cryptography.x509.oid import NameOID

API = "https://api.cloudflare.com/client/v4"
RENEW_BEFORE_DAYS = 30


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def cert_expiry(path: Path) -> datetime | None:
    try:
        cert = x509.load_pem_x509_certificate(path.read_bytes())
        return cert.not_valid_after_utc
    except Exception:
        return None


def ensure_cert(token: str, zone_name: str, cert_dir: Path) -> str:
    fullchain = cert_dir / "fullchain.pem"
    privkey = cert_dir / "privkey.pem"
    if fullchain.is_file() and privkey.is_file():
        exp = cert_expiry(fullchain)
        if exp is not None and (exp - datetime.now(timezone.utc)).days > RENEW_BEFORE_DAYS:
            return f"existing certificate valid until {exp.date()} — nothing to do"

    with httpx.Client(timeout=60, headers=_headers(token)) as client:
        r = client.get(f"{API}/zones", params={"name": zone_name})
        data = r.json()
        if r.status_code != 200 or not data.get("success"):
            raise RuntimeError(f"zone lookup failed (http {r.status_code}): {data.get('errors')}")
        zones = data.get("result") or []
        if not zones:
            raise RuntimeError(f"zone {zone_name} not found for this token")
        zone_id = zones[0]["id"]

        r = client.post(
            f"{API}/zones/{zone_id}/origin-tls-certificates",
            json={
                "hostnames": [zone_name, f"*.{zone_name}"],
                "request_type": "origin-rsa",
                "requested_validity": 5475,  # 15 years (max)
            },
        )
        data = r.json()
        if r.status_code not in (200, 201) or not data.get("success"):
            raise RuntimeError(
                f"origin cert issue failed (http {r.status_code}): {data.get('errors')} "
                "(token needs Zone -> SSL and Certificates -> Edit)"
            )
        result = data["result"]
        cert_pem = result["certificate"]
        key_pem = result["private_key"]

    cert_dir.mkdir(parents=True, exist_ok=True)
    tmp_cert = fullchain.with_suffix(".pem.tmp")
    tmp_key = privkey.with_suffix(".pem.tmp")
    tmp_cert.write_text(cert_pem)
    tmp_key.write_text(key_pem)
    os.chmod(tmp_key, 0o600)
    tmp_cert.replace(fullchain)
    tmp_key.replace(privkey)
    os.chmod(privkey, 0o600)
    exp = cert_expiry(fullchain)
    return f"issued new wildcard certificate for *.{zone_name} (expires {exp.date() if exp else '?'})"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--loop", action="store_true", help="re-check every 24h")
    args = parser.parse_args()

    token = os.environ.get("CLOUDFIRE_API_TOKEN", "").strip()
    zone_name = os.environ.get("CF_ZONE_NAME", "").strip() or os.environ.get("BASE_DOMAIN", "").strip()
    cert_dir = Path(os.environ.get("CERTS_DIR", "/certs"))
    if not token:
        print("[certs] FATAL: CLOUDFIRE_API_TOKEN is empty", flush=True)
        sys.exit(2)
    if not zone_name:
        print("[certs] FATAL: CF_ZONE_NAME/BASE_DOMAIN is empty", flush=True)
        sys.exit(2)

    while True:
        try:
            print(f"[certs] {ensure_cert(token, zone_name, cert_dir)}", flush=True)
        except Exception as exc:
            print(f"[certs] ERROR: {exc}", flush=True)
            if not args.loop:
                sys.exit(1)
        if not args.loop:
            break
        time.sleep(86400)


if __name__ == "__main__":
    main()
