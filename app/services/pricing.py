"""Seed + lookup for product/plans/node/settings. Prices live in DB (spec §6/§7);
these seeds are the spec's example numbers, editable via DB/admin later."""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import Node, Plan, Product, Setting

DEFAULT_SETTINGS = {
    "referral_percent": "10",          # % commission on real purchases
    "grace_days": "7",                 # monthly grace after expiry
    "topup_min_usd": "1",
    "topup_max_usd": "500",
    "manual_card_number": "",          # shown for manual top-ups (else env)
}

FAOXIMA_MONTHLY = [(1, "0.99"), (3, "2.82"), (6, "5.64"), (12, "10.69")]


async def seed_if_empty(session: AsyncSession) -> None:
    product = (await session.execute(select(Product).where(Product.slug == "faoxima"))).scalar_one_or_none()
    if product is None:
        product = Product(
            slug="faoxima",
            title_fa="فاکسیما (Faoxima)",
            desc_fa="ربات تلگرام + مینی‌اپ + پنل مدیریت فارسی؛ متصل به مرزبان، پاسارگارد، 3x-ui و رمناوِیو.",
            image=get_settings().product_image,
            is_active=True,
        )
        session.add(product)
        await session.flush()

        for i, (months, price) in enumerate(FAOXIMA_MONTHLY):
            session.add(Plan(product_id=product.id, kind="monthly", months=months,
                             price_usd=Decimal(price), cpu_limit=Decimal("1.00"),
                             mem_limit_mb=512, pids_limit=256, sort_order=i))
        session.add(Plan(product_id=product.id, kind="hourly", hourly_price_usd=Decimal("0.00176"),
                         min_balance_hours=48, cpu_limit=Decimal("1.00"), mem_limit_mb=512,
                         pids_limit=256, sort_order=10))
        session.add(Plan(product_id=product.id, kind="trial", trial_hours=6,
                         cpu_limit=Decimal("1.00"), mem_limit_mb=512, pids_limit=256, sort_order=20))

    if (await session.execute(select(Node).where(Node.name == "local"))).scalar_one_or_none() is None:
        session.add(Node(name="local", docker_host="tcp://docker-socket-proxy:2375", max_instances=100))

    for key, value in DEFAULT_SETTINGS.items():
        if (await session.execute(select(Setting).where(Setting.key == key))).scalar_one_or_none() is None:
            session.add(Setting(key=key, value=value))
    await session.commit()


async def get_setting(session: AsyncSession, key: str, default: str = "") -> str:
    row = (await session.execute(select(Setting).where(Setting.key == key))).scalar_one_or_none()
    if row is not None and row.value != "":
        return row.value
    return default


async def list_plans(session: AsyncSession, product_id: int, kind: str) -> list[Plan]:
    stmt = (select(Plan)
            .where(Plan.product_id == product_id, Plan.kind == kind, Plan.is_active.is_(True))
            .order_by(Plan.sort_order))
    return list((await session.execute(stmt)).scalars().all())
