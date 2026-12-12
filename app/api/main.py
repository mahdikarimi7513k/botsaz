"""Platform API + Mini App backend (spec S12).

Auth: Telegram WebApp initData validated server-side
(secret = HMAC_SHA256(key="WebAppData", msg=bot_token);
check_string = sorted `key=value` lines; hash compared in constant time;
auth_date freshness enforced). The user id is taken ONLY from validated
initData, never from the request body.
"""
import asyncio
import hashlib
import hmac as hmac_mod
import json
import os
import re
import time
import uuid
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs

import httpx
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select

from app.core.config import get_settings
from app.core.crypto import decrypt, fingerprint
from app.db.models import Instance, Payment, Plan, Product, User
from app.db.session import SessionFactory
from app.provisioner.client import ProvisionerClient, ProvisionerError
from app.services import instances as inst_svc
from app.services import payments as pay_svc
from app.services import wallet as wallet_svc
from app.services.pricing import list_plans

S = get_settings()
STATIC_DIR = Path(__file__).resolve().parent / "static"
RECEIPT_DIR = Path(os.environ.get("RECEIPT_DIR", "/app/data/receipts"))
provisioner = ProvisionerClient()
app = FastAPI(title="botsaz-api")
TOKEN_RE = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,40}$")
MAX_INITDATA_AGE = 86400


# ── initData auth ─────────────────────────────────────────────────────────────

def validate_init_data(init_data: str, bot_token: str) -> dict:
    parsed = parse_qs(init_data, keep_blank_values=True)
    received_hash = (parsed.pop("hash", [None])[0] or "")
    if not received_hash:
        raise HTTPException(status_code=401, detail="invalid initData")
    check_string = "\n".join(f"{k}={v[0]}" for k, v in sorted(parsed.items()))
    secret = hmac_mod.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac_mod.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac_mod.compare_digest(expected, received_hash):
        raise HTTPException(status_code=401, detail="invalid initData hash")
    try:
        auth_date = int(parsed["auth_date"][0])
    except (KeyError, IndexError, ValueError):
        raise HTTPException(status_code=401, detail="missing auth_date")
    if abs(time.time() - auth_date) > MAX_INITDATA_AGE:
        raise HTTPException(status_code=401, detail="initData expired")
    try:
        return json.loads(parsed["user"][0])
    except (KeyError, IndexError, json.JSONDecodeError):
        raise HTTPException(status_code=401, detail="missing user in initData")


async def current_user(authorization: str = Header(default="")) -> User:
    init_data = authorization.removeprefix("tma ").strip()
    if not init_data:
        raise HTTPException(status_code=401, detail="missing Authorization")
    tg_user = validate_init_data(init_data, S.telegram_bot_token)
    uid = int(tg_user["id"])
    async with SessionFactory() as session, session.begin():
        user = (await session.execute(select(User).where(User.id == uid))).scalar_one_or_none()
        if user is None:
            user = User(id=uid, username=tg_user.get("username"), first_name=tg_user.get("first_name"),
                        balance_usd=Decimal("0"))
            session.add(user)
            await session.flush()
        return user


def require_terms(user: User) -> None:
    if user.terms_accepted_at is None:
        raise HTTPException(status_code=403, detail="terms not accepted")


# ── helpers ───────────────────────────────────────────────────────────────────

def plan_label(plan: Plan) -> str:
    if plan.kind == "monthly":
        return f"{plan.months} ماهه"
    if plan.kind == "trial":
        return "تست رایگان"
    return "ساعتی"


def instance_view(inst: Instance, plan: Plan | None) -> dict:
    return {
        "id": inst.id, "bot_username": inst.bot_username, "status": inst.status,
        "billing_mode": inst.billing_mode, "is_trial": inst.is_trial,
        "plan_label": plan_label(plan) if plan else inst.billing_mode,
        "domain": inst.domain,
        "expires_at": inst.expires_at.isoformat() if inst.expires_at else None,
        "created_at": inst.created_at.isoformat() if inst.created_at else None,
    }


async def _provision_task(instance_id: int, payload: dict) -> None:
    job_id = None
    try:
        job_id = await provisioner.start_provision(payload)
        deadline = time.time() + 420
        job: dict = {}
        while time.time() < deadline:
            job = await provisioner.get_job(job_id)
            if job.get("status") in ("done", "failed"):
                break
            await asyncio.sleep(3)
        if job.get("status") != "done":
            raise ProvisionerError(job.get("error") or "provisioning timed out")
        async with SessionFactory() as session, session.begin():
            await inst_svc.finalize_success(session, instance_id, job.get("container_id"))
    except Exception as exc:
        print(f"[api] provision failed for instance {instance_id}: {exc!r}", flush=True)
        if job_id:
            try:
                async with SessionFactory() as session:
                    inst = (await session.execute(select(Instance).where(Instance.id == instance_id))).scalar_one()
                    db_pass = decrypt(inst.db_password_encrypted)
                    domain = inst.domain
                await provisioner.delete(domain, inst.db_name, inst.db_user, db_pass, backup=False)
            except Exception:
                pass
        try:
            async with SessionFactory() as session, session.begin():
                await inst_svc.finalize_failure(session, instance_id, str(exc)[:500])
        except Exception:
            pass


async def _notify_owners_receipt(payment_id: int, user_id: int, amount: Decimal,
                                 file_bytes: bytes, filename: str, content_type: str) -> None:
    caption = f"پرداخت جدید در انتظار تأیید\nشماره پرداخت: #{payment_id}\nکاربر: {user_id}\nمبلغ: {amount} دلار"
    markup = {"inline_keyboard": [[
        {"text": "تأیید پرداخت", "callback_data": f"payment:approve:{payment_id}", "style": "success"},
        {"text": "رد پرداخت", "callback_data": f"payment:reject:{payment_id}", "style": "danger"},
    ]]}
    for oid in S.owner_ids:
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                await client.post(
                    f"https://api.telegram.org/bot{S.telegram_bot_token}/sendPhoto",
                    data={"chat_id": str(oid), "caption": caption,
                          "reply_markup": json.dumps(markup)},
                    files={"photo": (filename, file_bytes, content_type or "image/jpeg")},
                )
        except Exception as exc:
            print(f"[api] owner receipt notify failed: {exc!r}", flush=True)


# ── endpoints ─────────────────────────────────────────────────────────────────

@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/me")
async def me(user: User = Depends(current_user)) -> dict:
    return {
        "telegram_id": user.id, "username": user.username,
        "balance_usd": str(user.balance_usd),
        "terms_accepted": user.terms_accepted_at is not None,
        "support_username": S.support_username,
        "instance_mode": S.instance_mode,
    }


@app.post("/api/terms/accept")
async def accept_terms(user: User = Depends(current_user)) -> dict:
    from datetime import datetime, timezone

    async with SessionFactory() as session, session.begin():
        row = (await session.execute(select(User).where(User.id == user.id))).scalar_one()
        if row.terms_accepted_at is None:
            row.terms_accepted_at = datetime.now(timezone.utc)
    return {"ok": True}


@app.get("/api/catalog")
async def catalog(user: User = Depends(current_user)) -> list:
    require_terms(user)
    async with SessionFactory() as session:
        products = (await session.execute(
            select(Product).where(Product.is_active.is_(True)).order_by(Product.id)
        )).scalars().all()
        out = []
        for p in products:
            plans = []
            for kind in ("monthly", "hourly", "trial"):
                for pl in await list_plans(session, p.id, kind):
                    plans.append({
                        "id": pl.id, "kind": pl.kind, "months": pl.months,
                        "trial_hours": pl.trial_hours,
                        "price_usd": str(pl.price_usd) if pl.price_usd is not None else None,
                        "hourly_price_usd": str(pl.hourly_price_usd) if pl.hourly_price_usd is not None else None,
                        "min_balance_hours": pl.min_balance_hours,
                        "label": plan_label(pl),
                    })
            out.append({"id": p.id, "slug": p.slug, "title_fa": p.title_fa,
                        "desc_fa": p.desc_fa, "plans": plans})
        return out


class TopupRequest(BaseModel):
    amount_usd: str


@app.post("/api/topups/manual")
async def create_topup(req: TopupRequest, user: User = Depends(current_user)) -> dict:
    require_terms(user)
    try:
        amount = Decimal(req.amount_usd)
    except Exception:
        raise HTTPException(status_code=400, detail="invalid amount")
    async with SessionFactory() as session, session.begin():
        payment = await pay_svc.create_manual_topup(session, user.id, amount)
        pid = payment.id
    return {"payment_id": pid, "amount_usd": str(amount),
            "card_number": S.manual_card_number, "status": "pending"}


@app.post("/api/topups/{payment_id}/receipt")
async def upload_receipt(payment_id: int, file: UploadFile = File(...),
                         user: User = Depends(current_user)) -> dict:
    require_terms(user)
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="empty file")
    RECEIPT_DIR.mkdir(parents=True, exist_ok=True)
    stored = RECEIPT_DIR / f"payment-{payment_id}-{uuid.uuid4().hex[:8]}-{file.filename or 'receipt.jpg'}"
    stored.write_bytes(data)
    async with SessionFactory() as session, session.begin():
        payment = await pay_svc.mark_awaiting_approval(session, payment_id, str(stored))
        amount = Decimal(payment.amount_usd)
        owner_id = payment.user_id
    if owner_id != user.id:
        raise HTTPException(status_code=403, detail="not your payment")
    await _notify_owners_receipt(payment_id, user.id, amount, data,
                                  file.filename or "receipt.jpg", file.content_type or "image/jpeg")
    return {"ok": True, "status": "awaiting_approval"}


class PurchaseRequest(BaseModel):
    product_id: int
    plan_id: int
    bot_token: str
    admin_telegram_id: int


@app.post("/api/instances")
async def purchase(req: PurchaseRequest, user: User = Depends(current_user)) -> dict:
    require_terms(user)
    token = req.bot_token.strip()
    if not TOKEN_RE.match(token):
        raise HTTPException(status_code=400, detail="invalid bot token format")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.get(f"https://api.telegram.org/bot{token}/getMe")
            me_data = resp.json()
    except Exception:
        raise HTTPException(status_code=502, detail="telegram unreachable")
    if resp.status_code != 200 or not me_data.get("ok"):
        raise HTTPException(status_code=400, detail="bot token rejected by telegram")
    bot_username = (me_data.get("result") or {}).get("username")
    if not bot_username:
        raise HTTPException(status_code=400, detail="bot has no username")

    async with SessionFactory() as session, session.begin():
        product = (await session.execute(select(Product).where(Product.id == req.product_id))).scalar_one_or_none()
        plan = (await session.execute(select(Plan).where(Plan.id == req.plan_id))).scalar_one_or_none()
        if product is None or plan is None or plan.product_id != product.id:
            raise HTTPException(status_code=400, detail="invalid product/plan")
        try:
            inst = await inst_svc.create_purchase(
                session, user_id=user.id, product_id=product.id, plan=plan,
                bot_token=token, bot_username=bot_username,
                admin_telegram_id=req.admin_telegram_id,
                idempotency_key=f"buy:{user.id}:{uuid.uuid4().hex}",
            )
        except inst_svc.DuplicateToken:
            raise HTTPException(status_code=409, detail="token already registered")
        except wallet_svc.InsufficientFunds:
            raise HTTPException(status_code=402, detail="insufficient balance")
        payload = {
            "slug": inst.domain, "image": S.product_image,
            "delivery_mode": S.instance_mode,
            "domain": f"{inst.domain}.{S.base_domain}" if S.instance_mode == "webhook" else None,
            "bot_token": token, "admin_telegram_id": inst.admin_telegram_id,
            "db_name": inst.db_name, "db_user": inst.db_user,
            "db_password": decrypt(inst.db_password_encrypted),
            "max_connections": 20,
            "limits": {"cpu": float(plan.cpu_limit), "mem_mb": plan.mem_limit_mb, "pids": plan.pids_limit},
        }
        inst_id = inst.id
    asyncio.create_task(_provision_task(inst_id, payload))
    return {"instance_id": inst_id, "status": "provisioning", "bot_username": bot_username}


@app.get("/api/instances")
async def my_instances(user: User = Depends(current_user)) -> list:
    require_terms(user)
    async with SessionFactory() as session:
        mine = (await session.execute(
            select(Instance).where(Instance.user_id == user.id, Instance.status != "deleted")
            .order_by(Instance.created_at.desc())
        )).scalars().all()
        out = []
        for inst in mine:
            plan = (await session.execute(select(Plan).where(Plan.id == inst.plan_id))).scalar_one_or_none()
            out.append(instance_view(inst, plan))
        return out


async def _owned_instance(session, instance_id: int, user_id: int) -> Instance:
    inst = (await session.execute(select(Instance).where(Instance.id == instance_id))).scalar_one_or_none()
    if inst is None or inst.user_id != user_id:
        raise HTTPException(status_code=404, detail="instance not found")
    return inst


@app.get("/api/instances/{instance_id}")
async def get_instance(instance_id: int, user: User = Depends(current_user)) -> dict:
    require_terms(user)
    async with SessionFactory() as session:
        inst = await _owned_instance(session, instance_id, user.id)
        plan = (await session.execute(select(Plan).where(Plan.id == inst.plan_id))).scalar_one_or_none()
        return instance_view(inst, plan)


@app.post("/api/instances/{instance_id}/{action}")
async def instance_action(instance_id: int, action: str, user: User = Depends(current_user)) -> dict:
    require_terms(user)
    if action not in ("stop", "start", "restart"):
        raise HTTPException(status_code=400, detail="unknown action")
    async with SessionFactory() as session:
        inst = await _owned_instance(session, instance_id, user.id)
        domain = inst.domain
    try:
        await getattr(provisioner, action)(domain)
    except ProvisionerError as exc:
        raise HTTPException(status_code=502, detail=str(exc)[:300])
    async with SessionFactory() as session, session.begin():
        row = (await session.execute(select(Instance).where(Instance.id == instance_id))).scalar_one()
        row.status = "stopped" if action == "stop" else "running"
    return {"ok": True, "status": row.status}


class DeleteRequest(BaseModel):
    confirm_username: str


@app.delete("/api/instances/{instance_id}")
async def delete_instance(instance_id: int, req: DeleteRequest, user: User = Depends(current_user)) -> dict:
    require_terms(user)
    async with SessionFactory() as session:
        inst = await _owned_instance(session, instance_id, user.id)
        if (req.confirm_username or "").lstrip("@").lower() != (inst.bot_username or "").lower():
            raise HTTPException(status_code=400, detail="username confirmation mismatch")
        payload = {"db_name": inst.db_name, "db_user": inst.db_user,
                   "db_password": decrypt(inst.db_password_encrypted), "domain": inst.domain}
    try:
        await provisioner.delete(payload["domain"], payload["db_name"], payload["db_user"],
                                 payload["db_password"], backup=True)
    except ProvisionerError as exc:
        raise HTTPException(status_code=502, detail=str(exc)[:300])
    async with SessionFactory() as session, session.begin():
        row = (await session.execute(select(Instance).where(Instance.id == instance_id))).scalar_one()
        row.status = "deleted"
    return {"ok": True}


@app.get("/{full_path:path}")
def spa(full_path: str):
    return FileResponse(STATIC_DIR / "index.html")
