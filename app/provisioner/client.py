"""Async client for the provisioner internal API (bot/worker side)."""
import httpx

from app.core.config import get_settings


class ProvisionerError(Exception):
    def __init__(self, message: str, stage: str | None = None):
        super().__init__(message)
        self.stage = stage


class ProvisionerClient:
    def __init__(self) -> None:
        s = get_settings()
        self.base = s.provisioner_url.rstrip("/")
        self.headers = {"X-API-Key": s.provisioner_api_key}

    async def _req(self, method: str, path: str, **kw) -> dict:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.request(method, self.base + path, headers=self.headers, **kw)
            if resp.status_code >= 400:
                raise ProvisionerError(f"provisioner {method} {path} -> {resp.status_code}: {resp.text[:300]}")
            return resp.json()

    async def start_provision(self, payload: dict) -> str:
        data = await self._req("POST", "/jobs/provision", json=payload)
        return data["job_id"]

    async def get_job(self, job_id: str) -> dict:
        return await self._req("GET", f"/jobs/{job_id}")

    async def stop(self, slug: str) -> None:
        await self._req("POST", f"/instances/{slug}/stop")

    async def start(self, slug: str) -> None:
        await self._req("POST", f"/instances/{slug}/start")

    async def restart(self, slug: str) -> None:
        await self._req("POST", f"/instances/{slug}/restart")

    async def delete(self, slug: str, db_name: str, db_user: str, db_password: str, backup: bool = True) -> dict:
        return await self._req("DELETE", f"/instances/{slug}", json={
            "db_name": db_name, "db_user": db_user, "db_password": db_password, "backup": backup,
        })

    async def logs(self, slug: str, tail: int = 100) -> str:
        data = await self._req("GET", f"/instances/{slug}/logs", params={"tail": tail})
        return data.get("logs", "")
