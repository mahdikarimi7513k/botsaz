"""Sales bot (Kurigram) — full purchase flow (spec §6/§7):

/start -> terms gate (S1) -> main menu (colored) -> products -> plans ->
token (deleted on receipt, getMe-validated, duplicate-checked) -> admin id ->
summary -> atomic wallet debit (idempotent) -> provisioner job with live
progress edits -> success (running instance + referral commission) or
failure (auto-refund, S3). Manual top-ups with receipt + owner approval (S4).
Instance management: restart/stop/start/logs/delete-by-typing/convert (S8).
Billing lifecycle (hourly charge, expiry, grace) lives in app/workers.
"""
import asyncio
import json
import re
import secrets
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import redis.asyncio as aioredis
import yaml
from pyrogram import Client, filters, idle
from pyrogram.enums import ParseMode
from pyrogram.errors import MessageNotModified
from pyrogram.types import CallbackQuery, Message
from sqlalchemy import func, select

from app.bot import keyboards as kb
from app.core.config import get_settings
from app.core.crypto import decrypt, fingerprint
from app.db.models import Instance, Payment, Plan, Product, Referral, User
from app.db.session import SessionFactory
from app.provisioner.client import ProvisionerClient, ProvisionerError
from app.services import instances as inst_svc
from app.services import payments as pay_svc
from app.services import wallet as wallet_svc
from app.services.pricing import get_setting, list_plans, seed_if_empty

S = get_settings()
TEXTS = yaml.safe_load((Path(__file__).resolve().parent / "texts_fa.yaml").read_text(encoding="utf-8"))
BOT_USERNAME = ""
MINIAPP_URL = S.miniapp_url or f"https://panel.{S.base_domain}"
TOKEN_RE = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,40}$")
STAGE_TEXT_KEYS = {
    "queued": "stage_queued", "creating_db": "stage_creating_db",
    "starting_container": "stage_starting_container",
    "waiting_health": "stage_waiting_health", "done": "stage_done",
}

redis_cli = aioredis.from_url(S.redis_url, decode_responses=True)
provisioner = ProvisionerClient()


# ── state (Redis, TTL) ────────────────────────────────────────────────────────

async def get_state(uid: int) -> dict | None:
    raw = await redis_cli.get(f"botstate:{uid}")
    return json.loads(raw) if raw else None


async def set_state(uid: int, state: dict) -> None:
    await redis_cli.set(f"botstate:{uid}", json.dumps(state), ex=900)


async def pop_state(uid: int) -> dict | None:
    raw = await redis_cli.getdel(f"botstate:{uid}")
    return json.loads(raw) if raw else None


async def clear_state(uid: int) -> None:
    await redis_cli.delete(f"botstate:{uid}")


# ── users ─────────────────────────────────────────────────────────────────────

async def ensure_user(uid: int, username: str | None, ref_by: int | None = None) -> User:
    async with SessionFactory() as session, session.begin():
        user = (await session.execute(select(User).where(User.id == uid))).scalar_one_or_none()
        if user is None:
            valid_ref = None
            if ref_by and ref_by != uid:
                exists = (await session.execute(select(User.id).where(User.id == ref_by))).first()
                valid_ref = ref_by if exists else None
            user = User(id=uid, username=username, ref_by=valid_ref, balance_usd=Decimal("0"))
            session.add(user)
            if valid_ref:
                session.add(Referral(referrer_id=valid_ref, referred_id=uid))
            await session.flush()
        elif username and user.username != username:
            user.username = username
            await session.flush()
        return user


# ── rendering helpers ─────────────────────────────────────────────────────────

def fmt_money(d: Decimal) -> str:
    return f"{d:.2f}"


def fmt_dt(dt: datetime | None) -> str:
    if dt is None:
        return "—"
    from jdatetime import fromgregorian

    return fromgregorian(datetime=dt.astimezone(ZoneInfo("Asia/Tehran"))).strftime("%Y/%m/%d %H:%M")


def status_label(status: str) -> str:
    return TEXTS.get(f"status_{status}", status)


async def safe_edit(message: Message, text: str, reply_markup=None) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup, parse_mode=ParseMode.DISABLED)
    except MessageNotModified:
        pass
    except Exception as exc:
        print(f"[sales-bot] edit failed: {exc!r}", flush=True)


async def show_terms(message: Message) -> None:
    await safe_edit(message, TEXTS["terms_title"] + "\n\n" + TEXTS["terms_body"], kb.render_terms(TEXTS))


async def show_menu(message: Message, uid: int) -> None:
    await safe_edit(message, TEXTS["menu_title"], kb.render_main_menu(TEXTS, uid in S.owner_ids, S.channel_url, MINIAPP_URL))


async def answer(query: CallbackQuery, text: str | None = None, alert: bool = False) -> None:
    try:
        await query.answer(text, show_alert=alert)
    except Exception:
        pass


# ── telegram token validation ─────────────────────────────────────────────────

async def telegram_api(token: str, method: str) -> tuple[int, dict]:
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.get(f"https://api.telegram.org/bot{token}/{method}")
            return resp.status_code, resp.json()
    except Exception:
        return 0, {}


# ── handlers ──────────────────────────────────────────────────────────────────

_client_kwargs: dict = {"bot_token": S.telegram_bot_token or None, "in_memory": True}
if S.telegram_api_id and S.telegram_api_hash:
    # Kurigram/Pyrogram requires api_id+api_hash for new authorizations even
    # for bot tokens (error: "The API key is required for new authorizations").
    _client_kwargs.update({"api_id": S.telegram_api_id, "api_hash": S.telegram_api_hash})
app = Client("sales_bot", **_client_kwargs)


@app.on_message(filters.command("start") & filters.private)
async def on_start(client: Client, message: Message) -> None:
    user = message.from_user
    ref_by = None
    if message.command and len(message.command) > 1 and str(message.command[1]).lstrip("-").isdigit():
        ref_by = int(message.command[1])
    me = await ensure_user(user.id, user.username, ref_by)
    if me.terms_accepted_at is None:
        await message.reply_text(TEXTS["terms_title"] + "\n\n" + TEXTS["terms_body"],
                                 reply_markup=kb.render_terms(TEXTS), parse_mode=ParseMode.DISABLED)
    else:
        await message.reply_text(TEXTS["welcome_back"],
                                 reply_markup=kb.render_main_menu(TEXTS, user.id in S.owner_ids, S.channel_url, MINIAPP_URL),
                                 parse_mode=ParseMode.DISABLED)


async def _instance_label(session, inst: Instance) -> str:
    plan = (await session.execute(select(Plan).where(Plan.id == inst.plan_id))).scalar_one()
    plan_label = plan.kind if plan.kind != "monthly" else f"{plan.months} ماهه"
    if inst.is_trial:
        plan_label = TEXTS["trial_label"]
    return f"@{inst.bot_username or inst.domain} — {plan_label} — {status_label(inst.status)}"


async def _show_instance_detail(message: Message, uid: int, instance_id: int) -> None:
    async with SessionFactory() as session:
        inst = (await session.execute(select(Instance).where(Instance.id == instance_id))).scalar_one_or_none()
        if inst is None or inst.user_id != uid:
            await safe_edit(message, TEXTS["manage_empty"], kb.render_back_only(TEXTS, "menu:home"))
            return
        label = await _instance_label(session, inst)
    can_convert = inst.is_trial and inst.status in ("expired", "suspended")
    text = TEXTS["instance_detail"].format(
        bot_username=inst.bot_username or inst.domain,
        status=status_label(inst.status),
        plan=label.split(" — ")[1] if " — " in label else inst.billing_mode,
        expires=fmt_dt(inst.expires_at),
    )
    await safe_edit(message, text, kb.render_instance_detail(TEXTS, inst.id, inst.status, can_convert))


async def _run_provision(client: Client, message: Message, inst_id: int, payload: dict) -> None:
    """Drive a provisioner job to completion, editing progress in place."""
    chat_id = message.chat.id
    mid = message.id

    async def progress(text: str) -> None:
        try:
            await client.edit_message_text(chat_id, mid, text, parse_mode=ParseMode.DISABLED)
        except MessageNotModified:
            pass
        except Exception:
            pass

    job_id = None
    try:
        job_id = await provisioner.start_provision(payload)
        deadline = time.time() + 420
        job = {}
        while time.time() < deadline:
            job = await provisioner.get_job(job_id)
            if job.get("status") in ("done", "failed"):
                break
            await progress(TEXTS["install_starting"] + "\n" + TEXTS.get(STAGE_TEXT_KEYS.get(job.get("stage", ""), ""), job.get("stage", "")))
            await asyncio.sleep(3)
        if job.get("status") != "done":
            raise ProvisionerError(job.get("error") or "provisioning timed out", stage=job.get("stage"))

        async with SessionFactory() as session, session.begin():
            inst = await inst_svc.finalize_success(session, inst_id, job.get("container_id"))
            bot_username = inst.bot_username
        success_text = TEXTS["install_success"].format(bot_username=bot_username)
        if S.instance_mode in ("webhook", "tunnel"):
            success_text += "\n" + TEXTS.get("install_success_miniapp", "")
        await progress(success_text)
        try:
            await client.edit_message_reply_markup(
                chat_id, mid,
                kb.markup([[kb.btn_url(TEXTS["btn_open_bot"], f"https://t.me/{bot_username}")],
                           [kb.btn_blue(TEXTS["btn_manage"], "menu:manage")]]),
            )
        except Exception:
            pass
    except Exception as exc:
        print(f"[sales-bot] provision failed for instance {inst_id}: {exc!r}", flush=True)
        if job_id:
            try:
                async with SessionFactory() as session:
                    inst = (await session.execute(select(Instance).where(Instance.id == inst_id))).scalar_one()
                    payload_del = {"db_name": inst.db_name, "db_user": inst.db_user,
                                   "db_password": decrypt(inst.db_password_encrypted)}
                await provisioner.delete(inst.domain, **payload_del, backup=False)
            except Exception:
                pass
        try:
            async with SessionFactory() as session, session.begin():
                await inst_svc.finalize_failure(session, inst_id, str(exc)[:500])
        except Exception:
            pass
        await progress(TEXTS["install_failed"])


@app.on_callback_query()
async def on_callback(client: Client, query: CallbackQuery) -> None:
    data = query.data or ""
    uid = query.from_user.id
    msg = query.message
    try:
        me = await ensure_user(uid, query.from_user.username)
        if me.terms_accepted_at is None and data != "terms:accept":
            await show_terms(msg)
            await answer(query)
            return

        if data == "terms:accept":
            async with SessionFactory() as session, session.begin():
                u = (await session.execute(select(User).where(User.id == uid))).scalar_one()
                u.terms_accepted_at = datetime.now(timezone.utc)
            await show_menu(msg, uid)

        elif data == "menu:home":
            await clear_state(uid)
            await show_menu(msg, uid)

        elif data == "menu:create":
            async with SessionFactory() as session:
                products = (await session.execute(
                    select(Product).where(Product.is_active.is_(True)).order_by(Product.id)
                )).scalars().all()
                items = [(p.id, p.title_fa) for p in products]
            await safe_edit(msg, TEXTS["products_title"], kb.render_products(TEXTS, items))

        elif data.startswith("prod:view:"):
            pid = int(data.split(":")[-1])
            async with SessionFactory() as session:
                product = (await session.execute(select(Product).where(Product.id == pid))).scalar_one()
                monthly = await list_plans(session, pid, "monthly")
                hourly = (await list_plans(session, pid, "hourly")) or [None]
                trial = (await list_plans(session, pid, "trial")) or [None]
            text = TEXTS["product_card"].format(
                title=product.title_fa, desc=product.desc_fa,
                monthly_from=fmt_money(min(Decimal(p.price_usd) for p in monthly)) if monthly else "—",
                hourly_rate=fmt_money(Decimal(hourly[0].hourly_price_usd)) if hourly[0] else "—",
                trial_hours=trial[0].trial_hours if trial[0] else 6,
            )
            await safe_edit(msg, text, kb.render_product_card(TEXTS, pid))

        elif data.startswith("trial:start:"):
            pid = int(data.split(":")[-1])
            async with SessionFactory() as session:
                trial_plans = await list_plans(session, pid, "trial")
            if not trial_plans:
                await answer(query, TEXTS["generic_error"], alert=True)
                return
            async with SessionFactory() as session:
                already = (await session.execute(
                    select(Instance.id).where(Instance.user_id == uid, Instance.is_trial.is_(True))
                )).first()
            if already:
                await answer(query, "تست رایگان قبلاً برای حسابت استفاده شده است.", alert=True)
                return
            await set_state(uid, {"step": "await_token", "product_id": pid, "plan_id": trial_plans[0].id, "mode": "buy"})
            await safe_edit(msg, TEXTS["ask_token"], kb.render_back_only(TEXTS))

        elif data.startswith("plan:choose:") or data == "plan:choose":
            pid = int(data.split(":")[-1]) if ":" in data else 1
            st = await get_state(uid)
            back = "menu:manage" if (st and st.get("mode") == "convert") else f"prod:view:{pid}"
            if st:
                st["product_id"] = pid
                await set_state(uid, st)
            await safe_edit(msg, TEXTS["plan_choose_title"], kb.render_plan_choose(TEXTS, pid, back))

        elif data.startswith("plan:monthly:"):
            pid = int(data.split(":")[-1])
            async with SessionFactory() as session:
                plans = await list_plans(session, pid, "monthly")
            items = [(p.id, p.months, fmt_money(Decimal(p.price_usd))) for p in plans]
            await safe_edit(msg, TEXTS["monthly_title"], kb.render_monthly_plans(TEXTS, items, pid))

        elif data.startswith("plan:pick:"):
            plan_id = int(data.split(":")[-1])
            st = await get_state(uid) or {}
            if st.get("mode") == "convert":
                st.update({"step": "confirm", "plan_id": plan_id,
                           "idempotency_key": f"convert:{st['instance_id']}:{secrets.token_hex(8)}"})
                await set_state(uid, st)
                async with SessionFactory() as session:
                    plan = (await session.execute(select(Plan).where(Plan.id == plan_id))).scalar_one()
                    product = (await session.execute(select(Product).where(Product.id == plan.product_id))).scalar_one()
                    inst = (await session.execute(select(Instance).where(Instance.id == int(st["instance_id"])))) .scalar_one()
                text = TEXTS["summary_body"].format(
                    product=product.title_fa,
                    plan=f"{plan.months} ماهه",
                    price=fmt_money(inst_svc.plan_price(plan)),
                    bot_username=inst.bot_username, admin_id=inst.admin_telegram_id, webhook_warn="")
                await safe_edit(msg, text, kb.render_confirm(TEXTS))
            else:
                st.update({"step": "await_token", "plan_id": plan_id, "mode": st.get("mode", "buy")})
                if "product_id" not in st:
                    async with SessionFactory() as session:
                        plan = (await session.execute(select(Plan).where(Plan.id == plan_id))).scalar_one()
                        st["product_id"] = plan.product_id
                await set_state(uid, st)
                await safe_edit(msg, TEXTS["ask_token"], kb.render_back_only(TEXTS))

        elif data.startswith("plan:hourly:") and data != "plan:hourly:go":
            pid = int(data.split(":")[-1])
            async with SessionFactory() as session:
                hourly = (await list_plans(session, pid, "hourly")) or []
            if not hourly:
                await answer(query, TEXTS["generic_error"], alert=True)
                return
            plan = hourly[0]
            st = await get_state(uid) or {}
            st.update({"step": "await_token", "plan_id": plan.id, "mode": st.get("mode", "buy"), "product_id": pid})
            await set_state(uid, st)
            rate = Decimal(plan.hourly_price_usd)
            text = TEXTS["hourly_body"].format(rate=fmt_money(rate), min_hours=plan.min_balance_hours,
                                                min_amount=fmt_money(rate * plan.min_balance_hours))
            await safe_edit(msg, text, kb.markup([[kb.btn_green(TEXTS["btn_continue"], "plan:hourly:go")],
                                                   [kb.btn_red(TEXTS["btn_back"], f"plan:choose:{pid}")]]))

        elif data == "plan:hourly:go":
            st = await get_state(uid)
            if st and st.get("mode") == "convert" and st.get("instance_id"):
                st.update({"step": "confirm",
                           "idempotency_key": f"convert:{st['instance_id']}:{secrets.token_hex(8)}"})
                await set_state(uid, st)
                async with SessionFactory() as session:
                    plan = (await session.execute(select(Plan).where(Plan.id == int(st["plan_id"])))) .scalar_one()
                    product = (await session.execute(select(Product).where(Product.id == plan.product_id))).scalar_one()
                    inst = (await session.execute(select(Instance).where(Instance.id == int(st["instance_id"])))) .scalar_one()
                text = TEXTS["summary_body"].format(
                    product=product.title_fa, plan=TEXTS["btn_plan_hourly"],
                    price=fmt_money(inst_svc.plan_price(plan)),
                    bot_username=inst.bot_username, admin_id=inst.admin_telegram_id, webhook_warn="")
                await safe_edit(msg, text, kb.render_confirm(TEXTS))
            elif st and st.get("step") == "await_token":
                await safe_edit(msg, TEXTS["ask_token"], kb.render_back_only(TEXTS))
            else:
                await answer(query, TEXTS["generic_error"], alert=True)
                return

        elif data == "buy:confirm":
            st = await pop_state(uid)  # consumed once: double-clicks cannot double-charge
            if not st or st.get("step") != "confirm":
                await answer(query, TEXTS["order_already"], alert=True)
                return
            await safe_edit(msg, TEXTS["install_starting"], None)
            asyncio.create_task(_confirm_and_provision(client, msg, uid, st))

        elif data == "menu:manage":
            async with SessionFactory() as session:
                mine = (await session.execute(
                    select(Instance).where(Instance.user_id == uid, Instance.status != "deleted")
                    .order_by(Instance.created_at.desc()).limit(20)
                )).scalars().all()
                items = []
                for inst in mine:
                    items.append((inst.id, await _instance_label(session, inst)))
            if not items:
                await safe_edit(msg, TEXTS["manage_empty"], kb.render_back_only(TEXTS))
            else:
                await safe_edit(msg, TEXTS["manage_title"], kb.render_instance_list(TEXTS, items))

        elif data.startswith("inst:view:"):
            await _show_instance_detail(msg, uid, int(data.split(":")[-1]))

        elif data.startswith("inst:convert:"):
            inst_id = int(data.split(":")[-1])
            await set_state(uid, {"step": "convert_choose", "mode": "convert", "instance_id": inst_id})
            async with SessionFactory() as session:
                inst = (await session.execute(select(Instance).where(Instance.id == inst_id))).scalar_one()
            await safe_edit(msg, TEXTS["plan_choose_title"],
                            kb.render_plan_choose(TEXTS, inst.product_id, f"inst:view:{inst_id}"))

        elif data.startswith("inst:"):
            action, inst_id = data.split(":")[1], int(data.split(":")[-1])
            async with SessionFactory() as session:
                inst = (await session.execute(select(Instance).where(Instance.id == inst_id))).scalar_one()
            if action == "logs":
                try:
                    logs = await provisioner.logs(inst.domain, tail=60)
                except ProvisionerError as exc:
                    await answer(query, str(exc)[:180], alert=True)
                    return
                logs = logs.replace(decrypt(inst.bot_token_encrypted), "***")[-3000:]
                await safe_edit(msg, TEXTS["logs_title"].format(bot_username=inst.bot_username or inst.domain) + "\n" + logs,
                                kb.render_back_only(TEXTS, f"inst:view:{inst_id}"))
            elif action == "delete":
                await set_state(uid, {"step": "await_delete_text", "instance_id": inst_id})
                await safe_edit(msg, TEXTS["delete_prompt"].format(bot_username=inst.bot_username or inst.domain),
                                kb.render_back_only(TEXTS, f"inst:view:{inst_id}"))
            elif action in ("stop", "start", "restart"):
                try:
                    await getattr(provisioner, action)(inst.domain)
                    async with SessionFactory() as session, session.begin():
                        row = (await session.execute(select(Instance).where(Instance.id == inst_id))).scalar_one()
                        row.status = "stopped" if action == "stop" else "running"
                except ProvisionerError as exc:
                    await answer(query, str(exc)[:180], alert=True)
                    return
                await _show_instance_detail(msg, uid, inst_id)
            else:
                await _show_instance_detail(msg, uid, inst_id)

        elif data == "menu:account":
            async with SessionFactory() as session:
                bal = await wallet_svc.get_balance(session, uid)
            text = TEXTS["account_body"].format(uid=uid, balance=fmt_money(bal))
            await safe_edit(msg, text, kb.markup([[kb.btn_green(TEXTS["btn_topup"], "account:topup")],
                                                   [kb.btn_red(TEXTS["btn_back"], "menu:home")]]))

        elif data == "account:topup":
            await safe_edit(msg, TEXTS["topup_title"], kb.render_topup_presets(TEXTS, ["5", "10", "20", "50"]))

        elif data.startswith("topup:amt:"):
            amount = Decimal(data.split(":")[-1])
            await _start_topup(client, msg, uid, amount)

        elif data == "topup:custom":
            await set_state(uid, {"step": "await_amount"})
            await safe_edit(msg, TEXTS["ask_amount"], kb.render_back_only(TEXTS, "menu:account"))

        elif data == "menu:referral":
            async with SessionFactory() as session:
                joined = (await session.execute(select(func.count()).select_from(Referral).where(Referral.referrer_id == uid))).scalar()
                purchases = (await session.execute(select(func.count()).select_from(Instance).where(
                    Instance.user_id.in_(select(Referral.referred_id).where(Referral.referrer_id == uid)),
                    Instance.is_trial.is_(False), Instance.status != "failed"))).scalar()
                from app.db.models import Transaction as Tx

                comm = (await session.execute(select(func.coalesce(func.sum(Tx.amount_usd), 0)).where(
                    Tx.user_id == uid, Tx.type == "referral_commission"))).scalar()
            text = TEXTS["referral_body"].format(
                link=f"https://t.me/{BOT_USERNAME}?start={uid}" if BOT_USERNAME else str(uid),
                joined=joined, purchases=purchases, commission=fmt_money(Decimal(comm)))
            await safe_edit(msg, text, kb.render_back_only(TEXTS))

        elif data == "menu:support":
            await safe_edit(msg, TEXTS["support_body"].format(support=S.support_username), kb.render_back_only(TEXTS))

        elif data == "menu:miniapp":
            await answer(query, TEXTS["miniapp_soon"], alert=True)
            return

        elif data == "prod:demo":
            await answer(query, TEXTS["demo_soon"], alert=True)
            return

        elif data == "admin:stats" and uid in S.owner_ids:
            async with SessionFactory() as session:
                users = (await session.execute(select(func.count()).select_from(User))).scalar()
                running = (await session.execute(select(func.count()).select_from(Instance).where(Instance.status == "running"))).scalar()
                pending = (await session.execute(select(func.count()).select_from(Payment).where(Payment.status == "awaiting_approval"))).scalar()
            text = TEXTS["admin_body"].format(users=users, running=running, pending=pending)
            await safe_edit(msg, text, kb.render_admin(TEXTS))

        elif data == "admin:payments" and uid in S.owner_ids:
            async with SessionFactory() as session:
                pending = (await session.execute(
                    select(Payment).where(Payment.status == "awaiting_approval")
                    .order_by(Payment.id.desc()).limit(10)
                )).scalars().all()
            if not pending:
                await safe_edit(msg, TEXTS["no_pending_payments"], kb.render_back_only(TEXTS, "admin:stats"))
            else:
                rows = [[kb.btn_blue(f"#{p.id} — {p.user_id} — {fmt_money(Decimal(p.amount_usd))} دلار",
                                     f"payment:view:{p.id}")] for p in pending]
                rows.append([kb.btn_red(TEXTS["btn_back"], "admin:stats")])
                await safe_edit(msg, TEXTS["admin_body"].format(users="—", running="—", pending=len(pending)), kb.markup(rows))

        elif data.startswith("payment:view:") and uid in S.owner_ids:
            pid = int(data.split(":")[-1])
            async with SessionFactory() as session:
                p = (await session.execute(select(Payment).where(Payment.id == pid))).scalar_one()
            text = TEXTS["admin_payment_notice"].format(payment_id=p.id, uid=p.user_id, amount=fmt_money(Decimal(p.amount_usd)))
            await safe_edit(msg, text, kb.render_payment_admin(TEXTS, pid))

        elif data.startswith("payment:") and uid in S.owner_ids:
            action, pid = data.split(":")[1], int(data.split(":")[-1])
            try:
                async with SessionFactory() as session, session.begin():
                    if action == "approve":
                        payment = await pay_svc.approve_manual(session, pid, uid)
                        done_text = TEXTS["payment_done_approved"]
                        user_notice = TEXTS["payment_approved_user"].format(
                            payment_id=pid, amount=fmt_money(Decimal(payment.amount_usd)))
                    else:
                        payment = await pay_svc.reject_manual(session, pid, uid)
                        done_text = TEXTS["payment_done_rejected"]
                        user_notice = TEXTS["payment_rejected_user"].format(payment_id=pid)
            except pay_svc.InvalidPaymentState:
                await answer(query, TEXTS["generic_error"], alert=True)
                return
            await safe_edit(msg, done_text, kb.render_back_only(TEXTS, "admin:stats"))
            try:
                await client.send_message(payment.user_id, user_notice, parse_mode=ParseMode.DISABLED)
            except Exception:
                pass

        else:
            await show_menu(msg, uid)

        await answer(query)
    except Exception as exc:
        print(f"[sales-bot] callback failed: {exc!r}", flush=True)
        await answer(query, TEXTS["generic_error"], alert=True)


async def _start_topup(client: Client, message: Message, uid: int, amount: Decimal) -> None:
    async with SessionFactory() as session, session.begin():
        lo = Decimal(await get_setting(session, "topup_min_usd", "1"))
        hi = Decimal(await get_setting(session, "topup_max_usd", "500"))
        if amount < lo or amount > hi:
            await answer_text(client, message, TEXTS["amount_invalid"].format(min=lo, max=hi))
            return
        payment = await pay_svc.create_manual_topup(session, uid, amount)
        pid = payment.id
    card = S.manual_card_number
    if not card:
        async with SessionFactory() as session:
            card = await get_setting(session, "manual_card_number", "") or "—"
    await set_state(uid, {"step": "await_receipt", "payment_id": pid})
    await safe_edit(message, TEXTS["manual_instructions"].format(
        amount=fmt_money(amount), card=card, payment_id=pid), kb.render_back_only(TEXTS, "menu:account"))


async def answer_text(client: Client, message: Message, text: str) -> None:
    try:
        await message.reply_text(text, parse_mode=ParseMode.DISABLED)
    except Exception:
        pass


async def _confirm_and_provision(client: Client, message: Message, uid: int, st: dict) -> None:
    """Runs after buy:confirm (state already popped, so this runs exactly once)."""
    chat_id, mid = message.chat.id, message.id
    try:
        if st.get("mode") == "convert":
            await _do_convert(client, chat_id, mid, uid, st)
            return
        plan_id = int(st["plan_id"])
        bot_token = st["bot_token"]
        async with SessionFactory() as session, session.begin():
            plan = (await session.execute(select(Plan).where(Plan.id == plan_id))).scalar_one()
            product = (await session.execute(select(Product).where(Product.id == st["product_id"]))).scalar_one()
            inst = await inst_svc.create_purchase(
                session, user_id=uid, product_id=product.id, plan=plan,
                bot_token=bot_token, bot_username=st.get("bot_username"),
                admin_telegram_id=int(st["admin_telegram_id"]),
                idempotency_key=st["idempotency_key"],
            )
            payload = {
                "slug": inst.domain, "image": S.product_image,
                "delivery_mode": S.instance_mode,
                "domain": f"{inst.domain}.{S.base_domain}" if S.instance_mode == "webhook" else None,
                "bot_token": bot_token, "admin_telegram_id": inst.admin_telegram_id,
                "db_name": inst.db_name, "db_user": inst.db_user,
                "db_password": decrypt(inst.db_password_encrypted),
                "max_connections": 20,
                "limits": {"cpu": float(plan.cpu_limit), "mem_mb": plan.mem_limit_mb, "pids": plan.pids_limit},
            }
            inst_id = inst.id
        fake_msg = type("M", (), {"chat": type("C", (), {"id": chat_id})(), "id": mid})()
        await _run_provision(client, fake_msg, inst_id, payload)
    except inst_svc.DuplicateToken:
        await _edit_safe(client, chat_id, mid, TEXTS["token_duplicate"])
    except wallet_svc.InsufficientFunds:
        await _edit_safe(client, chat_id, mid, TEXTS["insufficient_balance"].format(
            balance="—", needed=fmt_money(Decimal(st.get("price", "0")))))
    except Exception as exc:
        print(f"[sales-bot] confirm failed: {exc!r}", flush=True)
        await _edit_safe(client, chat_id, mid, TEXTS["install_failed"])


async def _edit_safe(client: Client, chat_id: int, mid: int, text: str) -> None:
    try:
        await client.edit_message_text(chat_id, mid, text, parse_mode=ParseMode.DISABLED)
    except Exception:
        pass


async def _do_convert(client: Client, chat_id: int, mid: int, uid: int, st: dict) -> None:
    inst_id = int(st["instance_id"])
    plan_id = int(st["plan_id"])
    async with SessionFactory() as session, session.begin():
        plan = (await session.execute(select(Plan).where(Plan.id == plan_id))).scalar_one()
        inst = (await session.execute(select(Instance).where(Instance.id == inst_id))).scalar_one()
        price = inst_svc.plan_price(plan)
        if price > 0:
            await wallet_svc.debit(session, uid, price, "purchase", st["idempotency_key"],
                                   ref=inst.domain, meta={"convert": True, "plan_id": plan_id})
        inst.plan_id = plan_id
        inst.billing_mode = plan.kind
        inst.is_trial = False
        inst.status = "running"
        inst.expires_at = inst_svc.compute_expiry(plan, datetime.now(timezone.utc))
        inst.meta = {**(inst.meta or {}), "price_usd": str(price)}
        bot_username = inst.bot_username
        domain = inst.domain
    try:
        await provisioner.start(domain)
    except ProvisionerError:
        pass  # container may already be running; status in DB is authoritative here
    await _edit_safe(client, chat_id, mid, TEXTS["install_success"].format(bot_username=bot_username))


@app.on_message(filters.private & ~filters.command("start"))
async def on_private_text(client: Client, message: Message) -> None:
    uid = message.from_user.id
    st = await get_state(uid)
    if not st:
        return
    step = st.get("step")

    if step == "await_token" and message.text:
        token = message.text.strip()
        try:
            await message.delete()  # token message disappears immediately (S2)
        except Exception:
            pass
        if not TOKEN_RE.match(token):
            await message.reply_text(TEXTS["token_invalid"], parse_mode=ParseMode.DISABLED)
            return
        code, me = await telegram_api(token, "getMe")
        if code != 200 or not me.get("ok") or not (me.get("result") or {}).get("username"):
            await message.reply_text(TEXTS["token_invalid"], parse_mode=ParseMode.DISABLED)
            return
        fp = fingerprint(token)
        async with SessionFactory() as session:
            dup = (await session.execute(
                select(Instance.id).where(Instance.bot_token_fingerprint == fp, Instance.status != "deleted")
            )).first()
        if dup:
            await message.reply_text(TEXTS["token_duplicate"], parse_mode=ParseMode.DISABLED)
            return
        _, wh = await telegram_api(token, "getWebhookInfo")
        st.update({"step": "await_admin_id", "bot_token": token,
                   "bot_username": me["result"]["username"],
                   "webhook_warn": bool((wh.get("result") or {}).get("url"))})
        await set_state(uid, st)
        await message.reply_text(TEXTS["ask_admin_id"], parse_mode=ParseMode.DISABLED)
        return

    if step == "await_admin_id" and message.text:
        raw = message.text.strip()
        if not raw.isdigit() or int(raw) <= 0:
            await message.reply_text(TEXTS["admin_id_invalid"], parse_mode=ParseMode.DISABLED)
            return
        st.update({"step": "confirm", "admin_telegram_id": int(raw),
                   "idempotency_key": f"buy:{uid}:{secrets.token_hex(8)}"})
        await set_state(uid, st)
        async with SessionFactory() as session:
            plan = (await session.execute(select(Plan).where(Plan.id == int(st["plan_id"])))) .scalar_one()
            product = (await session.execute(select(Product).where(Product.id == int(st["product_id"])))) .scalar_one()
        price = inst_svc.plan_price(plan)
        plan_label = (f"{plan.months} ماهه" if plan.kind == "monthly"
                      else TEXTS["trial_label"] if plan.kind == "trial" else TEXTS["btn_plan_hourly"])
        warn = TEXTS["webhook_warn"] if st.get("webhook_warn") and S.instance_mode == "polling" else ""
        text = TEXTS["summary_body"].format(
            product=product.title_fa, plan=plan_label, price=fmt_money(price),
            bot_username=st["bot_username"], admin_id=raw, webhook_warn=warn)
        await message.reply_text(text, reply_markup=kb.render_confirm(TEXTS), parse_mode=ParseMode.DISABLED)
        return

    if step == "await_amount" and message.text:
        try:
            amount = Decimal(message.text.strip())
        except InvalidOperation:
            await message.reply_text(TEXTS["amount_invalid"].format(min="1", max="500"), parse_mode=ParseMode.DISABLED)
            return
        await _start_topup(client, message, uid, amount)
        return

    if step == "await_receipt":
        # Kurigram: message.photo is a single Photo object (not a list).
        file_id = None
        if message.photo:
            file_id = message.photo.file_id
        elif message.document and (message.document.mime_type or "").startswith("image/"):
            file_id = message.document.file_id
        if not file_id:
            await message.reply_text(TEXTS["receipt_wait_photo"], parse_mode=ParseMode.DISABLED)
            return
        pid = int(st["payment_id"])
        async with SessionFactory() as session, session.begin():
            payment = await pay_svc.mark_awaiting_approval(session, pid, file_id)
            amount = payment.amount_usd
        await clear_state(uid)
        await message.reply_text(TEXTS["receipt_received"], parse_mode=ParseMode.DISABLED)
        notice = TEXTS["admin_payment_notice"].format(payment_id=pid, uid=uid, amount=fmt_money(Decimal(amount)))
        for oid in S.owner_ids:
            try:
                # Forward the actual receipt photo with approve/reject buttons.
                await client.send_photo(oid, photo=file_id, caption=notice,
                                        reply_markup=kb.render_payment_admin(TEXTS, pid),
                                        parse_mode=ParseMode.DISABLED)
            except Exception as exc:
                print(f"[sales-bot] receipt photo forward to {oid} failed: {exc!r}", flush=True)
                try:
                    await client.send_message(oid, notice, reply_markup=kb.render_payment_admin(TEXTS, pid),
                                              parse_mode=ParseMode.DISABLED)
                except Exception as exc2:
                    print(f"[sales-bot] receipt notice to {oid} failed: {exc2!r}", flush=True)
        return

    if step == "await_delete_text" and message.text:
        inst_id = int(st["instance_id"])
        async with SessionFactory() as session:
            inst = (await session.execute(select(Instance).where(Instance.id == inst_id))).scalar_one()
        typed = message.text.strip().lstrip("@").lower()
        if typed != (inst.bot_username or "").lower():
            await message.reply_text(TEXTS["delete_wrong"], parse_mode=ParseMode.DISABLED)
            return
        await clear_state(uid)
        await message.reply_text("در حال حذف...", parse_mode=ParseMode.DISABLED)
        try:
            await provisioner.delete(inst.domain, inst.db_name, inst.db_user,
                                     decrypt(inst.db_password_encrypted), backup=True)
        except ProvisionerError as exc:
            await message.reply_text(str(exc)[:200], parse_mode=ParseMode.DISABLED)
            return
        async with SessionFactory() as session, session.begin():
            row = (await session.execute(select(Instance).where(Instance.id == inst_id))).scalar_one()
            row.status = "deleted"
        await message.reply_text(TEXTS["delete_done"], parse_mode=ParseMode.DISABLED)
        return


async def main() -> None:
    global BOT_USERNAME
    if not S.telegram_bot_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is empty — set it in .env")
    async with SessionFactory() as session, session.begin():
        await seed_if_empty(session)
    async with app:
        me = await app.get_me()
        BOT_USERNAME = me.username or ""
        print(f"[sales-bot] started @{BOT_USERNAME} id={me.id} owners={sorted(S.owner_ids)} mode={S.instance_mode}", flush=True)
        await idle()


if __name__ == "__main__":
    asyncio.run(main())
