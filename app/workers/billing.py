"""Billing worker (arq): hourly charges, trial/monthly expiry, grace, reminders.

Runs every minute. Every money mutation goes through the wallet service with
an idempotency key (hourly charge key includes instance + hour bucket), so a
worker restart mid-hour never double-charges.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
from arq import cron
from arq.connections import RedisSettings
from sqlalchemy import select

from app.core.config import get_settings
from app.core.crypto import decrypt
from app.db.models import Instance, Plan, User
from app.db.session import SessionFactory
from app.provisioner.client import ProvisionerClient, ProvisionerError
from app.services import wallet as wallet_svc
from app.services.pricing import get_setting

S = get_settings()
provisioner = ProvisionerClient()


async def _notify(user_id: int, text: str) -> None:
    if not S.telegram_bot_token:
        return
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            await client.post(
                f"https://api.telegram.org/bot{S.telegram_bot_token}/sendMessage",
                json={"chat_id": user_id, "text": text},
            )
    except Exception as exc:
        print(f"[billing] notify failed for {user_id}: {type(exc).__name__}", flush=True)


async def _suspend(inst: Instance, reason: str) -> None:
    try:
        await provisioner.stop(inst.domain)
    except ProvisionerError:
        pass
    async with SessionFactory() as session, session.begin():
        row = (await session.execute(select(Instance).where(Instance.id == inst.id))).scalar_one()
        row.status = "suspended"
        row.meta = {**(row.meta or {}), "suspend_reason": reason}
    await _notify(inst.user_id, f"ربات @{inst.bot_username or inst.domain} به علت {reason} متوقف شد. با شارژ/تمدید دوباره روشن می‌شود.")


async def _hourly_charge(inst: Instance, now: datetime) -> None:
    async with SessionFactory() as session:
        plan = (await session.execute(select(Plan).where(Plan.id == inst.plan_id))).scalar_one()
    price = Decimal(plan.hourly_price_usd or 0)
    bucket = int(now.timestamp()) // 3600
    try:
        async with SessionFactory() as session, session.begin():
            await wallet_svc.debit(session, inst.user_id, price, "hourly_charge",
                                   f"hourly:{inst.id}:{bucket}", ref=inst.domain, meta={"instance_id": inst.id})
            row = (await session.execute(select(Instance).where(Instance.id == inst.id))).scalar_one()
            row.last_billed_at = now
        # low-balance warning (<24h left), once per day
        async with SessionFactory() as session:
            bal = await wallet_svc.get_balance(session, inst.user_id)
        if bal < price * 24:
            day_key = f"hourly_warn_{now.date().isoformat()}"
            if day_key not in (inst.meta or {}):
                async with SessionFactory() as session, session.begin():
                    row = (await session.execute(select(Instance).where(Instance.id == inst.id))).scalar_one()
                    row.meta = {**(row.meta or {}), day_key: True}
                await _notify(inst.user_id, f"موجودی ربات @{inst.bot_username or inst.domain} کمتر از ۲۴ ساعت است. شارژ کن تا قطع نشود.")
    except wallet_svc.InsufficientFunds:
        await _suspend(inst, "تمام شدن موجودی")


async def _resume_suspended_hourly(inst: Instance) -> None:
    async with SessionFactory() as session:
        plan = (await session.execute(select(Plan).where(Plan.id == inst.plan_id))).scalar_one()
        bal = await wallet_svc.get_balance(session, inst.user_id)
    needed = Decimal(plan.hourly_price_usd or 0) * int(plan.min_balance_hours or 48)
    if bal >= needed:
        try:
            await provisioner.start(inst.domain)
        except ProvisionerError:
            return
        async with SessionFactory() as session, session.begin():
            row = (await session.execute(select(Instance).where(Instance.id == inst.id))).scalar_one()
            row.status = "running"
            row.meta = {k: v for k, v in (row.meta or {}).items() if not k.startswith("hourly_warn_")}
        await _notify(inst.user_id, f"ربات @{inst.bot_username or inst.domain} دوباره روشن شد.")


async def _check_expiry(inst: Instance, now: datetime, grace_days: int) -> None:
    if inst.expires_at is None:
        return
    meta = inst.meta or {}
    # reminders for monthly running instances
    if inst.billing_mode == "monthly" and inst.status == "running":
        secs = (inst.expires_at - now).total_seconds()
        stage = None
        if 0 < secs < 3600:
            stage = "1h"
        elif secs > 0:
            stage = str(int(secs // 86400))
            if stage not in ("7", "3", "1"):
                stage = None
        if stage and f"reminded_{stage}" not in meta:
            async with SessionFactory() as session, session.begin():
                row = (await session.execute(select(Instance).where(Instance.id == inst.id))).scalar_one()
                row.meta = {**(row.meta or {}), f"reminded_{stage}": True}
            await _notify(inst.user_id, f"ربات @{inst.bot_username or inst.domain} تا {'۱ ساعت' if stage == '1h' else stage + ' روز'} دیگر منقضی می‌شود. برای تمدید از «مدیریت ربات» اقدام کن.")
        return
    if inst.expires_at >= now:
        return
    # expired
    if inst.is_trial or inst.billing_mode == "trial":
        if inst.status == "running":
            try:
                await provisioner.stop(inst.domain)
            except ProvisionerError:
                pass
            async with SessionFactory() as session, session.begin():
                row = (await session.execute(select(Instance).where(Instance.id == inst.id))).scalar_one()
                row.status = "expired"
            await _notify(inst.user_id, f"تست رایگان ربات @{inst.bot_username or inst.domain} تمام شد. از «مدیریت ربات» می‌توانی آن را به پلن واقعی تبدیل کنی (داده‌ها حفظ شده‌اند).")
        return
    if inst.billing_mode == "monthly":
        grace_until_raw = meta.get("grace_until")
        if not grace_until_raw:
            grace_until = now + timedelta(days=grace_days)
            async with SessionFactory() as session, session.begin():
                row = (await session.execute(select(Instance).where(Instance.id == inst.id))).scalar_one()
                row.meta = {**(row.meta or {}), "grace_until": grace_until.isoformat()}
            await _suspend(inst, "انقضای پلن ماهانه")
            await _notify(inst.user_id, f"مهلت پرداخت (grace) ربات @{inst.bot_username or inst.domain} تا {grace_days} روز دیگر است؛ بعد از آن حذف می‌شود.")
            return
        grace_until = datetime.fromisoformat(grace_until_raw)
        if now > grace_until and inst.status != "deleted":
            try:
                await provisioner.delete(inst.domain, inst.db_name, inst.db_user,
                                         decrypt(inst.db_password_encrypted), backup=True)
            except ProvisionerError:
                pass
            async with SessionFactory() as session, session.begin():
                row = (await session.execute(select(Instance).where(Instance.id == inst.id))).scalar_one()
                row.status = "deleted"
            await _notify(inst.user_id, f"ربات @{inst.bot_username or inst.domain} بعد از مهلت پرداخت حذف شد (بکاپ دیتابیس نگهداری شده است).")


async def billing_tick(ctx) -> None:
    now = datetime.now(timezone.utc)
    async with SessionFactory() as session:
        grace_days = int(await get_setting(session, "grace_days", "7"))
        instances = (await session.execute(
            select(Instance).where(Instance.status.in_(["running", "suspended", "expired"]))
        )).scalars().all()
        plans = {p.id: p for p in (await session.execute(select(Plan))).scalars().all()}
    for inst in instances:
        try:
            if inst.billing_mode == "hourly" and inst.status == "running":
                await _hourly_charge(inst, now)
            elif inst.billing_mode == "hourly" and inst.status == "suspended":
                await _resume_suspended_hourly(inst)
            else:
                await _check_expiry(inst, now, grace_days)
        except Exception as exc:
            print(f"[billing] instance {inst.id} tick failed: {exc!r}", flush=True)


class WorkerSettings:
    functions = [billing_tick]
    cron_jobs = [cron(billing_tick, minute=set(range(60)), second=0, run_at_startup=True)]
    redis_settings = RedisSettings(
        host=S.redis_host, port=S.redis_port,
        password=S.redis_password or None, database=0,
    )
