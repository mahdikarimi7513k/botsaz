"""Mini App API test: valid Telegram initData -> 200 /api/me; tampered -> 401; SPA served."""
import hashlib
import hmac
import json
import os
import time
import urllib.parse

import httpx

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
BASE = "http://localhost:8000"


def make_init_data(uid: int, tamper: bool = False) -> str:
    fields = {
        "user": json.dumps({"id": uid, "username": "ownertest", "first_name": "Owner"}),
        "auth_date": str(int(time.time())),
        "query_id": "AAEtest",
    }
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    good = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    fields["hash"] = ("0" * 64) if tamper else good
    return urllib.parse.urlencode(fields)


def main() -> None:
    with httpx.Client(timeout=20) as c:
        r = c.get(BASE + "/api/me", headers={"Authorization": "tma " + make_init_data(9223498710)})
        print("valid initData ->", r.status_code, r.text[:200])
        assert r.status_code == 200, r.text
        assert r.json()["telegram_id"] == 9223498710

        r2 = c.get(BASE + "/api/me", headers={"Authorization": "tma " + make_init_data(9223498710, tamper=True)})
        print("tampered initData ->", r2.status_code)
        assert r2.status_code == 401

        r3 = c.get(BASE + "/")
        print("SPA / ->", r3.status_code, "html" if "<html" in r3.text else "NO-HTML")
        assert r3.status_code == 200 and "پلتفرم هاست ربات" in r3.text
    print("ALL API TESTS PASSED")


if __name__ == "__main__":
    main()
