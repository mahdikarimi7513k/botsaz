"""Platform DB models (spec §5). Money is always Decimal, never float."""
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)  # telegram id
    username: Mapped[str | None] = mapped_column(String(64))
    first_name: Mapped[str | None] = mapped_column(String(128))
    ref_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    balance_usd: Mapped[object] = mapped_column(Numeric(18, 8), nullable=False, default=0)
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_banned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Referral(Base):
    __tablename__ = "referrals"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    referrer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    referred_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    title_fa: Mapped[str] = mapped_column(String(128), nullable=False)
    desc_fa: Mapped[str] = mapped_column(Text, nullable=False, default="")
    image: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Plan(Base):
    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # monthly|hourly|trial
    months: Mapped[int | None] = mapped_column(Integer)
    trial_hours: Mapped[int | None] = mapped_column(Integer)
    price_usd: Mapped[object | None] = mapped_column(Numeric(18, 8))       # monthly/trial price (monthly kind)
    hourly_price_usd: Mapped[object | None] = mapped_column(Numeric(18, 8))  # hourly kind
    min_balance_hours: Mapped[int] = mapped_column(Integer, default=48, nullable=False)
    cpu_limit: Mapped[object] = mapped_column(Numeric(6, 2), nullable=False, default=1)  # cores
    mem_limit_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=512)
    pids_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=256)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Node(Base):
    __tablename__ = "nodes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    docker_host: Mapped[str] = mapped_column(String(255), nullable=False, default="tcp://docker-socket-proxy:2375")
    max_instances: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Instance(Base):
    __tablename__ = "instances"
    __table_args__ = (
        Index("ix_instances_user_status", "user_id", "status"),
        Index("ix_instances_status_expires", "status", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="provisioning")
    # provisioning|running|stopped|suspended|expired|deleting|deleted|failed
    bot_username: Mapped[str | None] = mapped_column(String(64))
    bot_token_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    bot_token_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    admin_telegram_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    domain: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)  # u-xxxxxxxx slug (also container/DNS label)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), nullable=False, default=1)
    container_id: Mapped[str | None] = mapped_column(String(128))
    container_name: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    db_name: Mapped[str] = mapped_column(String(64), nullable=False)
    db_user: Mapped[str] = mapped_column(String(64), nullable=False)
    db_password_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    billing_mode: Mapped[str] = mapped_column(String(16), nullable=False)  # monthly|hourly|trial
    is_trial: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    meta: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_billed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_transactions_idempotency_key"),
        Index("ix_transactions_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    # topup|purchase|renewal|hourly_charge|refund|referral_commission|admin_adjust
    amount_usd: Mapped[object] = mapped_column(Numeric(18, 8), nullable=False)  # signed
    balance_after: Mapped[object] = mapped_column(Numeric(18, 8), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(191), nullable=False)
    ref: Mapped[str | None] = mapped_column(String(128))
    meta: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    gateway: Mapped[str] = mapped_column(String(32), nullable=False)  # manual|nowpayments|plisio
    gateway_invoice_id: Mapped[str | None] = mapped_column(String(191))
    amount_usd: Mapped[object] = mapped_column(Numeric(18, 8), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    # pending|awaiting_approval|confirmed|partial|expired|failed|rejected
    raw_payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    actor_id: Mapped[int | None] = mapped_column(BigInteger)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target: Mapped[str | None] = mapped_column(String(191))
    meta: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
