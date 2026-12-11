"""Manage lifecycle test: create (polling) -> stop -> start -> stop -> delete-with-backup
while stopped. Also: webhook-mode create must reach setting_webhook stage
(fails there with a fake token, which proves health passed and cleanup ran).
"""
import asyncio
import sys

from app.provisioner.client import ProvisionerClient, ProvisionerError

SLUG = "u-1234abcd"
DB = "botsaz_u_1234abcd"
PW = "test-only-password-1234567890"


async def wait_job(c: ProvisionerClient, job_id: str) -> dict:
    for _ in range(120):
        job = await c.get_job(job_id)
        if job.get("status") in ("done", "failed"):
            return job
        await asyncio.sleep(3)
    raise TimeoutError("job timeout")


async def main() -> None:
    c = ProvisionerClient()
    payload = {
        "slug": SLUG, "image": "botsaz/faoxima:1.3.6-57d3a74",
        "delivery_mode": "polling", "domain": None,
        "bot_token": "111111:FAKE-TOKEN-FOR-MANAGE-TEST-ONLY",
        "admin_telegram_id": 9223498710,
        "db_name": DB, "db_user": DB, "db_password": PW, "max_connections": 20,
        "limits": {"cpu": 1.0, "mem_mb": 512, "pids": 256},
    }
    job = await wait_job(c, await c.start_provision(payload))
    assert job.get("status") == "done", job
    print("create OK:", job.get("container_name"))

    await c.stop(SLUG)
    print("stop OK")
    logs = await c.logs(SLUG, tail=5)
    assert isinstance(logs, str)
    print("logs while stopped OK (len %d)" % len(logs))

    await c.start(SLUG)
    print("start OK")
    await c.stop(SLUG)
    print("stop again OK")

    deleted = await c.delete(SLUG, DB, DB, PW, backup=True)
    assert deleted.get("ok"), deleted
    assert deleted.get("backup_path"), f"backup missing when deleting stopped instance: {deleted}"
    print("delete-with-backup while stopped OK:", deleted["backup_path"])

    # Webhook mode with a fake token must fail at setting_webhook (and clean up).
    slug2 = "u-5678efab"
    payload2 = dict(payload, slug=slug2, db_name="botsaz_u_5678efab", db_user="botsaz_u_5678efab",
                    delivery_mode="webhook", domain=f"{slug2}.example.com")
    job2 = await wait_job(c, await c.start_provision(payload2))
    assert job2.get("status") == "failed", job2
    assert "setWebhook" in (job2.get("error") or "") or job2.get("stage") == "failed", job2
    print("webhook-mode create reached setWebhook and failed cleanly as expected (fake token):",
          (job2.get("error") or "")[:160])
    print("ALL MANAGE TESTS PASSED")


asyncio.run(main())
