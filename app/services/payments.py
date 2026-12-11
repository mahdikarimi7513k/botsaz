"""Payments: manual gateway now (card-to-card with receipt + admin approval).
NowPayments/Plisio plug into the same shape in M6 (create -> pending ->
gateway webhook/poll -> confirmed -> wallet credit with idempotency key)."""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditLog, Payment
from app.services import wallet


class InvalidPaymentState(Exception):
    pass


async def create_manual_topup(session: AsyncSession, user_id: int, amount: Decimal) -> Payment:
    if amount <= 0:
        raise ValueError("amount must be positive")
    payment = Payment(user_id=user_id, gateway="manual", amount_usd=amount, status="pending", raw_payload={})
    session.add(payment)
    await session.flush()
    session.add(AuditLog(actor_id=user_id, action="payment.created", target=str(payment.id),
                         meta={"amount": str(amount), "gateway": "manual"}))
    await session.flush()
    return payment


async def mark_awaiting_approval(session: AsyncSession, payment_id: int, receipt_file_id: str) -> Payment:
    payment = (await session.execute(
        select(Payment).where(Payment.id == payment_id).with_for_update()
    )).scalar_one()
    if payment.status != "pending":
        raise InvalidPaymentState(f"payment {payment_id} is {payment.status}, not pending")
    payment.status = "awaiting_approval"
    payment.raw_payload = {**(payment.raw_payload or {}), "receipt_file_id": receipt_file_id}
    await session.flush()
    return payment


async def approve_manual(session: AsyncSession, payment_id: int, actor_id: int) -> Payment:
    payment = (await session.execute(
        select(Payment).where(Payment.id == payment_id).with_for_update()
    )).scalar_one()
    if payment.status == "confirmed":
        return payment  # idempotent re-approve
    if payment.status != "awaiting_approval":
        raise InvalidPaymentState(f"payment {payment_id} is {payment.status}")
    await wallet.credit(session, payment.user_id, Decimal(payment.amount_usd), "topup",
                        f"topup:{payment.id}", ref=str(payment.id), meta={"gateway": "manual"})
    payment.status = "confirmed"
    session.add(AuditLog(actor_id=actor_id, action="payment.approved", target=str(payment.id),
                         meta={"user_id": payment.user_id, "amount": str(payment.amount_usd)}))
    await session.flush()
    return payment


async def reject_manual(session: AsyncSession, payment_id: int, actor_id: int) -> Payment:
    payment = (await session.execute(
        select(Payment).where(Payment.id == payment_id).with_for_update()
    )).scalar_one()
    if payment.status == "rejected":
        return payment
    if payment.status != "awaiting_approval":
        raise InvalidPaymentState(f"payment {payment_id} is {payment.status}")
    payment.status = "rejected"
    session.add(AuditLog(actor_id=actor_id, action="payment.rejected", target=str(payment.id), meta={}))
    await session.flush()
    return payment
