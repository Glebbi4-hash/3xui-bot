"""Оплата членского взноса клуба по СБП с подтверждением администратором.

Флоу:
  «⏳ Продлить» (user:renew:<uuid>)
    → правила клуба (при первом продлении или новой версии правил) → «Принимаю»
    → экран оплаты: сумма, номер для СБП, код платежа → «Я оплатил»
    → карточка администратору: «Подтвердить» / «Отклонить»
    → при подтверждении учётная запись продлевается на CLUB_PERIOD_DAYS
      от max(сейчас, текущий срок), пользователь получает уведомление.

Платежи и принятие правил хранятся в SQLite (CLUB_DB, по умолчанию club.db).

Команды: /terms, /paysupport (все), /payments (админ).

Переменные .env:
  CLUB_FEE=3000
  CLUB_PERIOD_DAYS=365
  PAY_PHONE=+7XXXXXXXXXX
  PAY_BANK=Т-Банк
  PAY_NAME=Глеб В.
  RULES_VERSION=1.0
  CLUB_DB=club.db
"""
import json
import logging
import os
import sqlite3
import time
from html import escape

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import Config
from services import XUIClient

logger = logging.getLogger(__name__)
router = Router()

ADMIN_TG = "Glebb14"
DAY_MS = 86400 * 1000

CLUB_FEE = int(os.getenv("CLUB_FEE", "3000"))
CLUB_PERIOD_DAYS = int(os.getenv("CLUB_PERIOD_DAYS", "365"))
PAY_PHONE = os.getenv("PAY_PHONE", "")
PAY_BANK = os.getenv("PAY_BANK", "")
PAY_NAME = os.getenv("PAY_NAME", "")
RULES_VERSION = os.getenv("RULES_VERSION", "1.0")
DB_PATH = os.getenv("CLUB_DB", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "club.db"))

RULES_SHORT = (
    "📜 <b>Правила клуба — коротко</b>\n\n"
    "• Это закрытый клуб, а не коммерческий сервис. Членский взнос — ваша доля "
    "расходов на серверы и инструменты, не оплата услуги.\n"
    "• <b>Гарантий бесперебойной работы нет (без SLA).</b> Возможны перерывы, "
    "в том числе из-за блокировок и сбоев у хостеров.\n"
    "• <b>Взнос не возвращается</b>, кроме технических ошибок: двойной платёж "
    "или платёж без продления.\n"
    "• Одна учётная запись — до 5 устройств. Доступ не передаётся третьим лицам.\n"
    "• Используйте доступ только законно. При нарушении доступ отключается без возврата взноса.\n"
    "• Хранятся только Telegram ID, данные о взносах и статистика подключений; "
    "содержимое трафика не анализируется.\n\n"
    "Полный текст: /terms"
)

RULES_FULL = (
    f"📜 <b>Правила закрытого клуба</b> (версия {RULES_VERSION})\n\n"
    "<b>1. Клуб.</b> Частный некоммерческий закрытый клуб для ограниченного круга лиц. "
    "Членство — только по личному приглашению администратора. Участники покрывают расходы "
    "на серверы и инструменты членскими взносами.\n\n"
    f"<b>2. Взнос.</b> Годовой, за одну учётную запись; продлевает доступ на {CLUB_PERIOD_DAYS} дней "
    "с даты окончания текущего срока. Размер рассчитывается по фактическим расходам; "
    "остаток по итогам года зачитывается во взнос следующего года. По итогам года администратор "
    "публикует отчёт о расходах и собранных взносах.\n\n"
    "<b>3. Без гарантий.</b> Доступ предоставляется «как есть». Взнос не означает соглашения "
    "об уровне обслуживания (SLA). Возможны перерывы и полная недоступность; они не являются "
    "основанием для возврата. Администратор вправе менять серверы, локации и протоколы.\n\n"
    "<b>4. Возврат.</b> Взнос не возвращается, в том числе при отказе от участия, отключении "
    "за нарушения и прекращении работы клуба. Исключения: платёж получен, но доступ не продлён "
    "по технической ошибке — доступ продлевается; двойной или ошибочный платёж — излишек возвращается.\n\n"
    "<b>5. Обязанности участника.</b> Соблюдать законодательство страны пребывания; не использовать "
    "доступ для мошенничества, спама, атак, распространения запрещённых материалов; "
    "не передавать и не перепродавать доступ; не превышать лимит устройств.\n\n"
    "<b>6. Права администратора.</b> Отключить доступ без возврата взноса при нарушении п. 5; "
    "устанавливать лимиты трафика и устройств; прекратить работу клуба с уведомлением в боте.\n\n"
    "<b>7. Данные.</b> Обрабатываются только Telegram ID и имя пользователя, данные о взносах, "
    "объём трафика и время последнего подключения. Содержимое трафика и история посещений "
    "не анализируются и не сохраняются. Данные не передаются третьим лицам, кроме случаев, "
    "прямо предусмотренных законом.\n\n"
    "<b>8. Ответственность.</b> Ограничена суммой последнего взноса. Администратор не отвечает "
    "за косвенные убытки и последствия использования доступа.\n\n"
    "<b>9. Изменения.</b> Новая редакция публикуется в боте; продолжение пользования означает согласие.\n\n"
    f"Вопросы: @{ADMIN_TG}, по оплате — /paysupport"
)


# ------------------------------------------------------------------ storage

def _db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE IF NOT EXISTS payments ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " tg_id INTEGER NOT NULL, username TEXT,"
        " client_uuid TEXT NOT NULL, inbound_id INTEGER, email TEXT,"
        " amount INTEGER NOT NULL, period_days INTEGER NOT NULL,"
        " status TEXT NOT NULL,"  # pending / claimed / applied / rejected / cancelled
        " rules_version TEXT,"
        " new_expiry INTEGER,"
        " created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS rules_accept ("
        " tg_id INTEGER PRIMARY KEY, version TEXT NOT NULL, accepted_at INTEGER NOT NULL)"
    )
    return conn


def _accepted(tg_id: int) -> bool:
    with _db() as c:
        row = c.execute("SELECT version FROM rules_accept WHERE tg_id=?", (tg_id,)).fetchone()
    return bool(row and row["version"] == RULES_VERSION)


def _accept(tg_id: int):
    with _db() as c:
        c.execute(
            "INSERT INTO rules_accept (tg_id, version, accepted_at) VALUES (?,?,?) "
            "ON CONFLICT(tg_id) DO UPDATE SET version=excluded.version, accepted_at=excluded.accepted_at",
            (tg_id, RULES_VERSION, int(time.time())),
        )


def _payment(pid: int):
    with _db() as c:
        return c.execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()


def _set_status(pid: int, status: str, from_statuses: tuple, **extra) -> bool:
    """Атомарно меняет статус, только если текущий — один из from_statuses."""
    sets = ", ".join(["status=?", "updated_at=?"] + [f"{k}=?" for k in extra])
    marks = ",".join("?" * len(from_statuses))
    with _db() as c:
        cur = c.execute(
            f"UPDATE payments SET {sets} WHERE id=? AND status IN ({marks})",
            (status, int(time.time()), *extra.values(), pid, *from_statuses),
        )
        return cur.rowcount == 1


# ------------------------------------------------------------------ panel

def _xui(config: Config) -> XUIClient:
    return XUIClient(config.PANEL_URL, config.PANEL_USERNAME,
                     config.PANEL_PASSWORD, config.API_TOKEN)


def _parse_clients(inbound: dict) -> list:
    raw = inbound.get("settings", "{}")
    try:
        data = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:
        return []
    return data.get("clients", []) or []


async def _find_client(config: Config, client_uuid: str):
    xui = _xui(config)
    try:
        await xui.login()
        inbounds = await xui.get_inbounds() or []
    finally:
        await xui.close()
    for ib in inbounds:
        for c in _parse_clients(ib):
            if c.get("id") == client_uuid:
                return c, ib
    return None, None


def _owned_by(client: dict, tg_id: int) -> bool:
    try:
        return int(client.get("tgId") or 0) == tg_id
    except (TypeError, ValueError):
        return False


def _fmt_date(ms: int) -> str:
    return time.strftime("%d.%m.%Y", time.localtime(ms / 1000)) if ms else "бессрочно"


def _contact_kb(*extra):
    b = InlineKeyboardBuilder()
    for text, data in extra:
        b.button(text=text, callback_data=data)
    b.button(text=f"✍️ Написать @{ADMIN_TG}", url=f"https://t.me/{ADMIN_TG}")
    b.adjust(1)
    return b.as_markup()


# ------------------------------------------------------------------ user flow

@router.callback_query(F.data.startswith("user:renew:"))
async def cb_renew(callback: CallbackQuery, config: Config):
    await callback.answer()
    client_uuid = callback.data.split(":", 2)[2]
    user_id = callback.from_user.id
    client, ib = await _find_client(config, client_uuid)
    if not client or not _owned_by(client, user_id):
        await callback.message.answer(
            "Учётная запись не найдена или привязана к другому аккаунту.",
            reply_markup=_contact_kb(),
        )
        return
    if not _accepted(user_id):
        b = InlineKeyboardBuilder()
        b.button(text="✅ Принимаю правила", callback_data=f"pay:accept:{client_uuid}")
        b.button(text="◀️ Назад", callback_data="user:subscriptions")
        b.adjust(1)
        await callback.message.answer(RULES_SHORT, reply_markup=b.as_markup(), parse_mode="HTML")
        return
    await _show_payment(callback, config, client, ib)


@router.callback_query(F.data.startswith("pay:accept:"))
async def cb_accept(callback: CallbackQuery, config: Config):
    await callback.answer("Правила приняты")
    client_uuid = callback.data.split(":", 2)[2]
    _accept(callback.from_user.id)
    client, ib = await _find_client(config, client_uuid)
    if not client or not _owned_by(client, callback.from_user.id):
        await callback.message.answer("Учётная запись не найдена.", reply_markup=_contact_kb())
        return
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await _show_payment(callback, config, client, ib)


async def _show_payment(callback: CallbackQuery, config: Config, client: dict, ib: dict):
    user = callback.from_user
    if not PAY_PHONE:
        await callback.message.answer(
            "Оплата пока не настроена. Напишите администратору.", reply_markup=_contact_kb()
        )
        logger.error("PAY_PHONE is not set in .env")
        return
    now = int(time.time())
    with _db() as c:
        # переиспользуем незавершённый платёж по этой же учётной записи
        row = c.execute(
            "SELECT id FROM payments WHERE tg_id=? AND client_uuid=? AND status='pending' "
            "ORDER BY id DESC LIMIT 1",
            (user.id, client["id"]),
        ).fetchone()
        if row:
            pid = row["id"]
        else:
            cur = c.execute(
                "INSERT INTO payments (tg_id, username, client_uuid, inbound_id, email, amount,"
                " period_days, status, rules_version, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,'pending',?,?,?)",
                (user.id, user.username or "", client["id"], ib["id"], client.get("email", ""),
                 CLUB_FEE, CLUB_PERIOD_DAYS, RULES_VERSION, now, now),
            )
            pid = cur.lastrowid

    exp = client.get("expiryTime") or 0
    base = max(exp, now * 1000)
    new_exp = base + CLUB_PERIOD_DAYS * DAY_MS
    fee_str = f"{CLUB_FEE:,}".replace(",", " ")
    recipient = " ".join(x for x in (escape(PAY_NAME), f"({escape(PAY_BANK)})" if PAY_BANK else "") if x)
    text = (
        "💳 <b>Членский взнос</b>\n\n"
        f"Учётная запись: <b>{escape(client.get('email', ''))}</b>\n"
        f"Сейчас действует до: {_fmt_date(exp)}\n"
        f"После оплаты — до: <b>{_fmt_date(new_exp)}</b>\n\n"
        f"Сумма: <b>{fee_str} ₽</b>\n\n"
        "Переведите по СБП по номеру телефона:\n"
        f"<code>{escape(PAY_PHONE)}</code>\n"
        + (f"Получатель: {recipient}\n" if recipient else "")
        + f"\nВ комментарии к переводу укажите: <code>Взнос {pid}</code>\n\n"
        "После перевода нажмите «Я оплатил» — продлю, как только увижу поступление."
    )
    b = InlineKeyboardBuilder()
    b.button(text="✅ Я оплатил", callback_data=f"pay:paid:{pid}")
    b.button(text="❌ Отмена", callback_data=f"pay:cancel:{pid}")
    b.adjust(1)
    await callback.message.answer(text, reply_markup=b.as_markup(), parse_mode="HTML")


@router.callback_query(F.data.startswith("pay:cancel:"))
async def cb_cancel(callback: CallbackQuery):
    pid = int(callback.data.split(":")[2])
    p = _payment(pid)
    if not p or p["tg_id"] != callback.from_user.id:
        return await callback.answer()
    _set_status(pid, "cancelled", ("pending",))
    await callback.answer("Отменено")
    await callback.message.edit_text("Оплата отменена. Продлить можно в любой момент кнопкой «⏳ Продлить».")


@router.callback_query(F.data.startswith("pay:paid:"))
async def cb_paid(callback: CallbackQuery, config: Config):
    pid = int(callback.data.split(":")[2])
    p = _payment(pid)
    if not p or p["tg_id"] != callback.from_user.id:
        return await callback.answer()
    if not _set_status(pid, "claimed", ("pending",)):
        return await callback.answer("Этот платёж уже отправлен на проверку", show_alert=True)
    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(
        f"⏳ Спасибо! Платёж <b>№{pid}</b> отправлен на проверку.\n"
        "Как только поступление подтвердится, придёт сообщение о продлении.",
        parse_mode="HTML",
    )
    username = f"@{escape(p['username'])}" if p["username"] else "без username"
    b = InlineKeyboardBuilder()
    b.button(text="✅ Подтвердить", callback_data=f"pay:ok:{pid}")
    b.button(text="❌ Отклонить", callback_data=f"pay:no:{pid}")
    b.adjust(2)
    text = (
        f"💳 <b>Платёж №{pid}</b> — ждёт подтверждения\n\n"
        f"Сумма: <b>{p['amount']} ₽</b> · комментарий «Взнос {pid}»\n"
        f"Учётная запись: <b>{escape(p['email'] or '')}</b>\n"
        f"Telegram: <code>{p['tg_id']}</code> {username}\n"
        f"Продление: +{p['period_days']} дн."
    )
    for admin_id in config.ADMIN_IDS:
        try:
            await callback.bot.send_message(admin_id, text, reply_markup=b.as_markup(), parse_mode="HTML")
        except Exception as e:
            logger.error("Payment %s: admin notify failed: %s", pid, e)


# ------------------------------------------------------------------ admin flow

@router.callback_query(F.data.startswith("pay:ok:"))
async def cb_confirm(callback: CallbackQuery, config: Config):
    if callback.from_user.id not in config.ADMIN_IDS:
        return await callback.answer()
    pid = int(callback.data.split(":")[2])
    p = _payment(pid)
    if not p or p["status"] not in ("claimed", "pending", "applying"):
        return await callback.answer(f"Платёж уже обработан: {p['status'] if p else 'нет'}", show_alert=True)

    client, ib = await _find_client(config, p["client_uuid"])
    if not client:
        return await callback.answer("Учётная запись не найдена в панели", show_alert=True)
    now_ms = int(time.time() * 1000)
    current_exp = client.get("expiryTime") or 0

    if p["status"] == "applying":
        new_exp = p["new_expiry"] or (max(current_exp, now_ms) + p["period_days"] * DAY_MS)
        if not p["new_expiry"]:
            _set_status(pid, "applying", ("applying",), new_expiry=new_exp)
        if current_exp >= new_exp:
            _set_status(pid, "applied", ("applying",), new_expiry=current_exp)
            await callback.answer("Продление уже применено в панели")
            await callback.message.edit_text(
                callback.message.html_text + f"\n\n✅ Подтверждено (срок уже был применён). Действует до {_fmt_date(current_exp)}",
                parse_mode="HTML",
            )
            return
    else:
        new_exp = max(current_exp, now_ms) + p["period_days"] * DAY_MS
        # сначала захватываем платёж вместе с целевым сроком, чтобы двойное нажатие не продлило дважды
        if not _set_status(pid, "applying", ("claimed", "pending"), new_expiry=new_exp):
            return await callback.answer("Платёж уже обрабатывается", show_alert=True)

    xui = _xui(config)
    try:
        await xui.login()
        ok = await xui.update_client(ib["id"], client["id"], expiryTime=new_exp, enable=True)
    finally:
        await xui.close()
    if not ok:
        _set_status(pid, "claimed", ("applying",))
        return await callback.answer("Панель не приняла продление — попробуйте ещё раз", show_alert=True)

    _set_status(pid, "applied", ("applying",), new_expiry=new_exp)
    await callback.answer("Продлено")
    await callback.message.edit_text(
        callback.message.html_text + f"\n\n✅ Подтверждено. Действует до {_fmt_date(new_exp)}",
        parse_mode="HTML",
    )
    try:
        await callback.bot.send_message(
            p["tg_id"],
            f"✅ <b>Взнос получен, спасибо!</b>\n\n"
            f"Учётная запись <b>{escape(p['email'] or '')}</b> продлена до <b>{_fmt_date(new_exp)}</b>.\n"
            "Настройки не меняются — переподключаться не нужно. Рад, что вы в клубе! 🙌",
            parse_mode="HTML",
        )
    except Exception as e:
        logger.warning("Payment %s: user notify failed: %s", pid, e)
    logger.info("Payment %s applied: %s +%sd -> %s", pid, p["email"], p["period_days"], new_exp)


@router.callback_query(F.data.startswith("pay:no:"))
async def cb_reject(callback: CallbackQuery, config: Config):
    if callback.from_user.id not in config.ADMIN_IDS:
        return await callback.answer()
    pid = int(callback.data.split(":")[2])
    p = _payment(pid)
    if not p or not _set_status(pid, "rejected", ("claimed", "pending")):
        return await callback.answer("Платёж уже обработан", show_alert=True)
    await callback.answer("Отклонено")
    await callback.message.edit_text(callback.message.html_text + "\n\n❌ Отклонено", parse_mode="HTML")
    try:
        await callback.bot.send_message(
            p["tg_id"],
            f"❌ Платёж <b>№{pid}</b> не найден среди поступлений.\n\n"
            f"Если вы переводили — напишите @{ADMIN_TG} и приложите скриншот перевода.",
            reply_markup=_contact_kb(), parse_mode="HTML",
        )
    except Exception as e:
        logger.warning("Payment %s: user notify failed: %s", pid, e)


def payment_summary():
    with _db() as c:
        rows = c.execute("SELECT * FROM payments ORDER BY id DESC LIMIT 25").fetchall()
        total = c.execute(
            "SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM payments WHERE status='applied'"
        ).fetchone()
    icons = {"pending": "⚪", "claimed": "🟡", "applying": "🟠", "applied": "🟢",
             "rejected": "🔴", "cancelled": "⚫"}
    lines = [
        f"{icons.get(r['status'], '?')} №{r['id']} · {escape(r['email'] or '')} · {r['amount']} ₽ · "
        f"{time.strftime('%d.%m %H:%M', time.localtime(r['updated_at']))}"
        for r in rows
    ]
    text = (
        f"💳 <b>Платежи</b> (последние {len(rows)})\n"
        f"Подтверждено всего: <b>{total['n']}</b> на <b>{total['s']} ₽</b>\n\n"
        + ("\n".join(lines) if lines else "Платежей пока нет.")
        + "\n\n🟡 ждёт подтверждения · 🟢 продлено · 🔴 отклонён · ⚪ не оплачен · ⚫ отменён"
    )
    return text


@router.message(Command("payments"))
async def cmd_payments(message: Message, config: Config):
    if message.from_user.id not in config.ADMIN_IDS:
        return
    await message.answer(payment_summary(), parse_mode="HTML")


# ------------------------------------------------------------------ public commands

@router.message(Command("terms"))
async def cmd_terms(message: Message):
    await message.answer(RULES_FULL, parse_mode="HTML")


@router.message(Command("paysupport"))
async def cmd_paysupport(message: Message):
    await message.answer(
        "Вопросы по оплате: напишите администратору и укажите номер платежа "
        "(«Взнос №…»), если он есть.",
        reply_markup=_contact_kb(),
    )
