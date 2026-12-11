"""Provisioner internal API. Only this service talks to Docker (via socket-proxy)."""
import os
import secrets
import uuid

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from app.core.config import get_settings
from app.provisioner.driver import DockerDriver, ProvisionError

settings = get_settings()
driver = DockerDriver(
    docker_host=os.environ.get("DOCKER_HOST", "tcp://docker-socket-proxy:2375"),
    mariadb_host=settings.mariadb_host,
    mariadb_user=settings.mariadb_provisioner_user,
    mariadb_password=settings.mariadb_provisioner_password,
    mariadb_port=settings.mariadb_port,
    customerdata_network=settings.customerdata_network,
    backup_dir=os.environ.get("BACKUP_DIR", "/backups"),
    edge_network=os.environ.get("EDGE_NETWORK", "botsaz_edge"),
)

app = FastAPI(title="provisioner")
jobs: dict[str, dict] = {}


def require_key(x_api_key: str = Header(default="")) -> None:
    if not secrets.compare_digest(x_api_key or "", settings.provisioner_api_key):
        raise HTTPException(status_code=401, detail="invalid api key")


class Limits(BaseModel):
    cpu: float = 1.0
    mem_mb: int = 512
    pids: int = 256


class ProvisionRequest(BaseModel):
    slug: str
    image: str
    delivery_mode: str = "polling"  # polling | webhook
    domain: str | None = None
    bot_token: str
    admin_telegram_id: int
    db_name: str
    db_user: str
    db_password: str
    max_connections: int = 20
    limits: Limits = Limits()


class DeleteRequest(BaseModel):
    db_name: str
    db_user: str
    db_password: str
    backup: bool = True


def _run_job(job_id: str, req: ProvisionRequest) -> None:
    job = jobs[job_id]

    def stage_cb(stage: str) -> None:
        job["stage"] = stage

    try:
        result = driver.provision(
            stage_cb,
            slug=req.slug, image=req.image, delivery_mode=req.delivery_mode,
            domain=req.domain, bot_token=req.bot_token,
            admin_telegram_id=req.admin_telegram_id,
            db_name=req.db_name, db_user=req.db_user, db_password=req.db_password,
            max_connections=req.max_connections,
            cpu=req.limits.cpu, mem_mb=req.limits.mem_mb, pids_limit=req.limits.pids,
        )
        job.update(status="done", stage="done", **result)
    except Exception as exc:
        msg = str(exc)
        # Never leak the bot token through job errors.
        msg = msg.replace(req.bot_token, "***") if req.bot_token else msg
        job.update(status="failed", stage="failed", error=msg[:2000])


@app.get("/health")
def health() -> dict:
    try:
        driver.client.ping()
        docker_ok = True
    except Exception:
        docker_ok = False
    return {"ok": docker_ok}


@app.post("/jobs/provision", status_code=202, dependencies=[Depends(require_key)])
def provision(req: ProvisionRequest, background: BackgroundTasks) -> dict:
    job_id = uuid.uuid4().hex
    jobs[job_id] = {"job_id": job_id, "status": "running", "stage": "queued", "error": None}
    background.add_task(_run_job, job_id, req)
    return {"job_id": job_id}


@app.get("/jobs/{job_id}", dependencies=[Depends(require_key)])
def get_job(job_id: str) -> dict:
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


def _op(slug: str, fn) -> dict:
    try:
        fn()
        return {"ok": True}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)[:500]) from exc


@app.post("/instances/{slug}/stop", dependencies=[Depends(require_key)])
def stop(slug: str) -> dict:
    return _op(slug, lambda: driver.stop(slug))


@app.post("/instances/{slug}/start", dependencies=[Depends(require_key)])
def start(slug: str) -> dict:
    return _op(slug, lambda: driver.start(slug))


@app.post("/instances/{slug}/restart", dependencies=[Depends(require_key)])
def restart(slug: str) -> dict:
    return _op(slug, lambda: driver.restart(slug))


@app.get("/instances/{slug}/logs", dependencies=[Depends(require_key)])
def logs(slug: str, tail: int = 100) -> dict:
    try:
        return {"logs": driver.logs(slug, tail=min(tail, 500))}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)[:500]) from exc


@app.delete("/instances/{slug}", dependencies=[Depends(require_key)])
def delete(slug: str, req: DeleteRequest) -> dict:
    try:
        result = driver.delete(slug, req.db_name, req.db_user, req.db_password, backup=req.backup)
        return {"ok": True, **result}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)[:500]) from exc
