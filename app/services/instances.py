"""Instance purchase/finalize logic shared by the sales bot.

Flow (spec S2/S3): validate -> atomic wallet debit (idempotent) -> instance
row (provisioning) -> provisioner job -> success: running (+ referral
commission) / failure: full refund + failed status. The bot drives the
progress UI by polling the provisioner job stage.
"""
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import encrypt, fingerprint
from app.db.models import AuditLog, Instance, Plan, User
from app.services import wallet
from app.services.pricing import get_setting


class DuplicateToken(Exception):
    pass


def add_months(dt: datetime, months: int) -> datetime:
    month = dt.month - 1 + months
    year = dt.year + month // 12
    month = month % 12 + 1
    day = min(dt.day, [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28,
                       31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
    return dt.replace(year=year, month=month, day=day)


def plan_price(plan: Plan) -> Decimal:
    if plan.kind == "hourly":
        return Decimal("0")
    return Decimal(plan.price_usd or 0)


def compute_expiry(plan: Plan, started: datetime) -> datetime | None:
    if plan.kind == "trial":
        return started + timedelta(hours=int(plan.trial_hours or 6))
    if plan.kind == "monthly":
        return add_months(started, int(plan.months or 1))
    return None  # hourly: billed continuously, no fixed expiry


async def create_purchase(session: AsyncSession, *, user_id: int, product_id: int, plan: Plan,
                          bot_token: str, bot_username: str | None, admin_telegram_id: int,
                          idempotency_key: str) -> Instance:
    fp = fingerprint(bot_token)
    existing = (await session.execute(
        select(Instance).where(Instance.bot_token_fingerprint == fp)
    )).scalar_one_or_none()
    if existing is not None and existing.status != "deleted":
        raise DuplicateToken("this bot token is already registered to an instance")

    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one()
    price = plan_price(plan)
    if plan.kind == "hourly":
        needed = Decimal(plan.hourly_price_usd or 0) * int(plan.min_balance_hours or 48)
        if Decimal(user.balance_usd) < needed:
            raise wallet.InsufficientFunds(f"hourly needs min balance {needed}")

    slug = "u-" + secrets.token_hex(4)
    db_name = f"botsaz_{slug.replace('-', '_')}"
    db_user = db_name
    db_password = secrets.token_urlsafe(24)

    charged = False
    if price > 0:
        await wallet.debit(session, user_id, price, "purchase", idempotency_key,
                           ref=slug, meta={"plan_id": plan.id, "kind": plan.kind})
        charged = True

    inst = Instance(
        user_id=user_id, product_id=product_id, plan_id=plan.id,
        status="provisioning", bot_username=bot_username,
        bot_token_encrypted=encrypt(bot_token), bot_token_fingerprint=fp,
        admin_telegram_id=admin_telegram_id, domain=slug,
        node_id=1, container_name=f"fx-{slug}",
        db_name=db_name, db_user=db_user, db_password_encrypted=encrypt(db_password),
        billing_mode=plan.kind, is_trial=(plan.kind == "trial"),
        meta={"buy_idempotency_key": idempotency_key, "price_usd": str(price), "charged": charged},
    )
    session.add(inst)
    await session.flush()
    session.add(AuditLog(actor_id=user_id, action="instance.purchase_started", target=slug,
                         meta={"plan_id": plan.id, "price": str(price)}))
    await session.flush()
    return inst


async def finalize_success(session: AsyncSession, instance_id: int, container_id: str | None) -> Instance:
    inst = (await session.execute(select(Instance).where(Instance.id == instance_id))).scalar_one()
    plan = (await session.execute(select(Plan).where(Plan.id == inst.plan_id))).scalar_one()
    now = datetime.now(timezone.utc)
    inst.status = "running"
    inst.container_id = container_id
    inst.started_at = now
    inst.expires_at = compute_expiry(plan, now)
    inst.last_billed_at = now if plan.kind == "hourly" else inst.last_billed_at
    await session.flush()
    session.add(AuditLog(actor_id=inst.user_id, action="instance.running", target=inst.domain, meta={}))

    # Referral commission: only on real purchases (never trial), idempotent.
    price = Decimal(inst.meta.get("price_usd", "0"))
    if not inst.is_trial and price > 0:
        owner = (await session.execute(select(User).where(User.id == inst.user_id))).scalar_one()
        if owner.ref_by:
            pct = Decimal(await get_setting(session, "referral_percent", "10"))
            commission = (price * pct / Decimal("100")).quantize(Decimal("0.00000001"))
            if commission > 0:
                await wallet.credit(session, owner.ref_by, commission, "referral_commission",
                                    f"ref:{inst.id}", ref=inst.domain,
                                    meta={"from_user": inst.user_id, "instance_id": inst.id})
    await session.flush()
    return inst


async def finalize_failure(session: AsyncSession, instance_id: int, error: str) -> Instance:
    inst = (await session.execute(select(Instance).where(Instance.id == instance_id))).scalar_one()
    inst.status = "failed"
    await session.flush()
    session.add(AuditLog(actor_id=inst.user_id, action="instance.failed", target=inst.domain,
                         meta={"error": error[:500]}))
    if inst.meta.get("charged"):
        price = Decimal(inst.meta.get("price_usd", "0"))
        if price > 0:
            await wallet.credit(session, inst.user_id, price, "refund", f"refund:{inst.id}",
                                ref=inst.domain, meta={"reason": "provision_failed"})
    await session.flush()
    return inst
