"""Wallet ledger test: idempotency, insufficient funds, concurrent debits."""
import asyncio
from decimal import Decimal

from sqlalchemy import func, select

from app.db.models import Transaction, User
from app.db.session import SessionFactory
from app.services import wallet


async def main() -> None:
    uid = 424242001
    async with SessionFactory() as s, s.begin():
        if (await s.execute(select(User).where(User.id == uid))).scalar_one_or_none() is None:
            s.add(User(id=uid, username="wallettest", balance_usd=Decimal("0")))
            await s.flush()
        # clean slate for reruns
        old = (await s.execute(select(Transaction).where(Transaction.user_id == uid))).scalars().all()
        for tx in old:
            await s.delete(tx)
        u = (await s.execute(select(User).where(User.id == uid))).scalar_one()
        u.balance_usd = Decimal("0")

    # credit twice with same idempotency key -> once
    async with SessionFactory() as s, s.begin():
        await wallet.credit(s, uid, Decimal("10"), "topup", "test-credit-1")
    async with SessionFactory() as s, s.begin():
        await wallet.credit(s, uid, Decimal("10"), "topup", "test-credit-1")
    async with SessionFactory() as s:
        bal = await wallet.get_balance(s, uid)
    assert bal == Decimal("10"), bal
    print("credit idempotent OK balance=", bal)

    # debit twice same key -> once
    async with SessionFactory() as s, s.begin():
        await wallet.debit(s, uid, Decimal("3"), "purchase", "test-debit-1")
    async with SessionFactory() as s, s.begin():
        await wallet.debit(s, uid, Decimal("3"), "purchase", "test-debit-1")
    async with SessionFactory() as s:
        bal = await wallet.get_balance(s, uid)
    assert bal == Decimal("7"), bal
    print("debit idempotent OK balance=", bal)

    # insufficient funds raises, balance unchanged
    try:
        async with SessionFactory() as s, s.begin():
            await wallet.debit(s, uid, Decimal("100"), "purchase", "test-debit-big")
        raise AssertionError("should have raised InsufficientFunds")
    except wallet.InsufficientFunds:
        print("insufficient funds OK")

    # concurrent debits: 10 tasks x $1 against $7 -> exactly 7 succeed
    results = []

    async def try_debit(i: int) -> None:
        try:
            async with SessionFactory() as s, s.begin():
                await wallet.debit(s, uid, Decimal("1"), "purchase", f"test-conc-{i}")
            results.append("ok")
        except wallet.InsufficientFunds:
            results.append("insufficient")

    await asyncio.gather(*[try_debit(i) for i in range(10)])
    async with SessionFactory() as s:
        bal = await wallet.get_balance(s, uid)
        total = (await s.execute(
            select(func.coalesce(func.sum(Transaction.amount_usd), 0)).where(Transaction.user_id == uid)
        )).scalar()
    assert results.count("ok") == 7, results
    assert bal == Decimal("0"), bal
    assert Decimal(total) == bal, (total, bal)
    print("concurrent debits OK: 7 succeeded, balance == ledger sum = 0")
    print("ALL WALLET TESTS PASSED")


asyncio.run(main())
