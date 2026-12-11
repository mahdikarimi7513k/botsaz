"""Provisioner e2e (fake bot token): create instance -> healthy -> delete with backup."""
import asyncio
import sys

from app.provisioner.client import ProvisionerClient

SLUG = "u-0badc0de"


async def main() -> None:
    c = ProvisionerClient()
    payload = {
        "slug": SLUG, "image": "botsaz/faoxima:1.3.6-57d3a74",
        "delivery_mode": "polling", "domain": None,
        "bot_token": "111111:FAKE-TOKEN-FOR-PROVISIONER-TEST-ONLY",
        "admin_telegram_id": 9223498710,
        "db_name": "botsaz_u_0badc0de", "db_user": "botsaz_u_0badc0de",
        "db_password": "test-only-password-1234567890", "max_connections": 20,
        "limits": {"cpu": 1.0, "mem_mb": 512, "pids": 256},
    }
    job_id = await c.start_provision(payload)
    print("job:", job_id, flush=True)
    for _ in range(120):
        job = await c.get_job(job_id)
        print("stage:", job.get("stage"), job.get("status"), flush=True)
        if job.get("status") == "done":
            break
        if job.get("status") == "failed":
            print("FAILED:", job.get("error"))
            sys.exit(1)
        await asyncio.sleep(5)
    else:
        print("TIMEOUT waiting for job")
        sys.exit(1)
    print("container:", job.get("container_name"), job.get("container_id", "")[:12])

    deleted = await c.delete(SLUG, payload["db_name"], payload["db_user"], payload["db_password"], backup=True)
    print("deleted:", deleted)


asyncio.run(main())
