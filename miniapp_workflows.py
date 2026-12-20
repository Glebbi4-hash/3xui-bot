"""Authenticated client and administrator workflows for the Mini App."""
import asyncio
from calendar import monthrange
from datetime import datetime
import logging
import re
import sqlite3
import tempfile
import time
from html import unescape
from pathlib import Path
from zoneinfo import ZoneInfo

from aiohttp import web
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from handlers import club, payments, server_stats
from services.client_directory import (
    client_detail, client_records, delete_client_record, panel_session, reset_traffic,
    set_profile_attached, update_client_fields,
)
from services.subscriptions import subscription_id, telegram_id

logger = logging.getLogger(__name__)
DAY_MS = 86400000
DB_PATH = Path("/etc/x-ui/x-ui.db")
RESTORE_LIMIT = 12 * 1024 * 1024
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,63}$")
EMAIL_FIND_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,63}")


def normalize_contact_email(raw):
    if raw is None:
        return ""
    if not isinstance(raw, str):
        return None
    text = raw.strip().lower()
    if not text:
        return ""
    if len(text) <= 120 and EMAIL_RE.fullmatch(text):
        return text
    return None


def extract_comment_email(comment):
    if not isinstance(comment, str):
        return ""
    match = EMAIL_FIND_RE.search(comment)
    if match and len(match.group(0)) <= 120:
        return match.group(0).lower()
    return ""


def merge_comment_email(comment, email):
    text = (comment or "").strip() if isinstance(comment, str) else ""
    if not text:
        return email
    if EMAIL_RE.fullmatch(text):
        return email
    if EMAIL_FIND_RE.search(text):
        if email:
            return EMAIL_FIND_RE.sub(email, text, count=1).strip()
        cleaned = EMAIL_FIND_RE.sub("", text, count=1)
        cleaned = re.sub(r"^\s*[|·—,\-]\s*", "", cleaned)
        cleaned = re.sub(r"\s*[|·—,\-]\s*$", "", cleaned)
        return cleaned.strip()
    return f"{email} | {text}" if email else text


def resolve_contact_email(rows, contacts=None, fallback_tg=0):
    for row in rows:
        found = extract_comment_email(row.get("comment"))
        if found:
            return found
    if contacts:
        for row in rows:
            tg = telegram_id(row)
            if tg and contacts.get(tg):
                return contacts[tg]
        if fallback_tg and contacts.get(fallback_tg):
            return contacts[fallback_tg]
    return ""


def expiry_for_months(months, now):
    if not months:
        return 0
    year, month = divmod(now.year * 12 + now.month - 1 + months, 12)
    day = min(now.day, monthrange(year, month + 1)[1])
    return int(now.replace(year=year, month=month + 1, day=day).timestamp() * 1000)


class WorkflowError(Exception):
    def __init__(self, message, status=400):
        self.message = message
        self.status = status


async def object_body(request):
    try:
        data = await request.json()
    except (ValueError, TypeError):
        data = None
    if not isinstance(data, dict):
        raise WorkflowError("Проверьте параметры запроса.")
    return data


def record_for(records, record_id):
    return next((row for row in records if row["id"] == record_id), None)


def select_owned(records, record_id, user):
    record = record_for(records, record_id)
    if not record or telegram_id(record) != user:
        raise WorkflowError("Подписка не найдена.", 404)
    return record


def database():
    connection = payments._db()
    connection.execute("""
        CREATE TABLE IF NOT EXISTS miniapp_access_requests (
            id INTEGER PRIMARY KEY, telegram_id INTEGER NOT NULL, name TEXT NOT NULL,
            devices INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            created_at INTEGER NOT NULL, email TEXT
        )
    """)
    connection.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS miniapp_one_open_access_request
        ON miniapp_access_requests(telegram_id) WHERE status IN ('pending','applying')
    """)
    def has_column(name):
        return any(row[1] == name for row in connection.execute(
            "PRAGMA table_info(miniapp_access_requests)"
        ))
    connection.execute("""
        CREATE TABLE IF NOT EXISTS user_contacts (
            telegram_id INTEGER PRIMARY KEY, email TEXT NOT NULL, updated_at INTEGER NOT NULL
        )
    """)
    if not has_column("requested_days") or not has_column("contact_email"):
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if not has_column("requested_days"):
                connection.execute("ALTER TABLE miniapp_access_requests ADD COLUMN requested_days INTEGER")
            if not has_column("contact_email"):
                connection.execute("ALTER TABLE miniapp_access_requests ADD COLUMN contact_email TEXT")
    return connection


def all_contact_emails():
    with database() as connection:
        rows = connection.execute("SELECT telegram_id, email FROM user_contacts").fetchall()
    return {row["telegram_id"]: row["email"] for row in rows}


def get_contact_email(tg_id):
    if not tg_id:
        return ""
    with database() as connection:
        row = connection.execute("SELECT email FROM user_contacts WHERE telegram_id=?", (tg_id,)).fetchone()
    return row["email"] if row else ""


def save_contact_email(tg_id, email):
    if not tg_id:
        return
    with database() as connection:
        if email:
            connection.execute(
                "INSERT OR REPLACE INTO user_contacts(telegram_id, email, updated_at) VALUES (?,?,?)",
                (tg_id, email, int(time.time())),
            )
        else:
            connection.execute("DELETE FROM user_contacts WHERE telegram_id=?", (tg_id,))


def traffic_counters(row):
    traffic = row.get("traffic") or {}
    return max(0, traffic.get("up") or 0), max(0, traffic.get("down") or 0)


def traffic_accounting(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS miniapp_traffic (
            record_id INTEGER NOT NULL, created INTEGER NOT NULL, up INTEGER NOT NULL, down INTEGER NOT NULL,
            lifetime INTEGER NOT NULL, month TEXT NOT NULL, monthly INTEGER NOT NULL, since INTEGER NOT NULL,
            PRIMARY KEY(record_id, created)
        )
    """)


def track_traffic(connection, rows, now):
    traffic_accounting(connection)
    month = now.strftime("%Y-%m")
    stamp = int(now.timestamp())
    for row in rows:
        key = (row["id"], row.get("createdAt") or 0)
        up, down = traffic_counters(row)
        before = connection.execute(
            "SELECT up,down,lifetime,month,monthly,since FROM miniapp_traffic WHERE record_id=? AND created=?", key
        ).fetchone()
        if before is None:
            lifetime, monthly, since = up + down, 0, stamp
        else:
            old_up, old_down, lifetime, old_month, monthly, since = before
            delta = (up - old_up if up >= old_up else up) + (down - old_down if down >= old_down else down)
            lifetime += delta
            if old_month == month:
                monthly += delta
            else:
                monthly, since = 0, stamp
        connection.execute(
            "INSERT OR REPLACE INTO miniapp_traffic VALUES (?,?,?,?,?,?,?,?)",
            (*key, up, down, lifetime, month, monthly, since),
        )


def subscription_usage(rows):
    if not rows:
        return {}
    now_month = datetime.now(ZoneInfo("Europe/Moscow")).strftime("%Y-%m")
    usage = {}
    connection = payments._db()
    try:
        traffic_accounting(connection)
        for row in rows:
            key = subscription_id(row) or row["id"]
            counters = connection.execute(
                "SELECT lifetime,month,monthly,since FROM miniapp_traffic WHERE record_id=? AND created=?",
                (row["id"], row.get("createdAt") or 0),
            ).fetchone()
            lifetime, month, monthly, since = counters or (sum(traffic_counters(row)), None, 0, None)
            usage.setdefault(key, []).append((lifetime, monthly, since if month == now_month else None))
    finally:
        connection.close()
    result = {}
    for key, totals in usage.items():
        known_month = [(monthly, since) for _, monthly, since in totals if since is not None]
        result[key] = {
            "total": sum(lifetime for lifetime, _, _ in totals),
            "month": sum(monthly for monthly, _ in known_month) if len(known_month) == len(totals) else None,
            "monthSince": max(since for _, since in known_month) if known_month else None,
            "monthMixed": len({since for _, since in known_month}) > 1,
        }
    return result


def suggested_access_name(row):
    name = re.sub(r"[^a-zA-Z0-9_]", "_", row["name"])[:24].strip("_") or "member"
    return f"{name}_{row['telegram_id']}_{row['id']}"


def access_status(identifier, previous, status, email=None):
    with database() as connection:
        change = connection.execute(
            "UPDATE miniapp_access_requests SET status=?, email=COALESCE(?,email) WHERE id=? AND status=?",
            (status, email, identifier, previous),
        )
        return change.rowcount == 1


def payment_view(row):
    return {key: row[key] for key in ("id", "email", "amount", "period_days", "status", "created_at", "new_expiry")}


def plain(telegram_html):
    return unescape(re.sub(r"<[^>]+>", "", telegram_html))


def database_backup():
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "backup.db"
        with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as source, sqlite3.connect(target) as copy:
            source.backup(copy)
            if copy.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise WorkflowError("Проверка резервной копии не прошла.", 502)
        return target.read_bytes()


def sqlite_copy(source, destination):
    with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as original:
        with sqlite3.connect(destination) as backup:
            original.backup(backup)


def schema(path):
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as connection:
        connection.execute("PRAGMA trusted_schema=OFF")
        if connection.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise WorkflowError("Файл базы данных повреждён.")
        return connection.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name"
        ).fetchall()


async def systemctl(action):
    process = await asyncio.create_subprocess_exec("/usr/bin/systemctl", action, "x-ui",
                                                     stdout=asyncio.subprocess.DEVNULL,
                                                     stderr=asyncio.subprocess.DEVNULL)
    if await process.wait():
        raise WorkflowError("Служба x-ui не подтвердила операцию.", 502)


def register(app, config, bot, public_url, public_record):
    broadcast_lock = asyncio.Lock()
    server_lock = asyncio.Lock()

    async def notify(user, message):
        if not bot:
            return False
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Открыть приложение", web_app=WebAppInfo(url=public_url))
        ]])
        try:
            await bot.send_message(user, message, reply_markup=markup)
            return True
        except TelegramAPIError:
            logger.warning("Mini App notification failed")
            return False

    async def notify_admins(message):
        return sum(await asyncio.gather(*(notify(user, message) for user in config.ADMIN_IDS)))

    async def profile(request):
        return web.json_response({"admin": request["is_admin"]})

    async def collect_subscription_traffic():
        while True:
            try:
                async with panel_session(config) as panel:
                    rows = await client_records(panel)
                with payments._db() as connection:
                    track_traffic(connection, rows, datetime.now(ZoneInfo("Europe/Moscow")))
            except (RuntimeError, ValueError, sqlite3.Error):
                logger.warning("Mini App traffic collection failed", exc_info=True)
            await asyncio.sleep(300)

    async def subscriptions(request):
        user = request["telegram_id"]
        async with panel_session(config) as panel:
            rows = [row for row in await client_records(panel) if telegram_id(row) == user]
        with database() as connection:
            applications = connection.execute(
                "SELECT id, name, devices, status, created_at, requested_days, contact_email FROM miniapp_access_requests "
                "WHERE telegram_id=? ORDER BY id DESC LIMIT 10", (user,),
            ).fetchall()
            history = connection.execute(
                "SELECT * FROM payments WHERE tg_id=? ORDER BY id DESC LIMIT 15", (user,),
            ).fetchall()
        contact_email = resolve_contact_email(rows, {user: get_contact_email(user)}, user)
        owned = {}
        usage = subscription_usage(rows)
        for row in rows:
            sub = subscription_id(row)
            key = sub or row["id"]
            if key not in owned or (not owned[key]["enable"] and row.get("enable")):
                owned[key] = {**public_record(row),
                              "subscriptionUrl": config.SUB_URL + sub if config.SUB_URL and sub else None,
                              "traffic": usage[key]}
        return web.json_response({
            "subscriptions": list(owned.values()), "requests": [dict(row) for row in applications],
            "payments": [payment_view(row) for row in history],
            "contactEmail": contact_email,
            "rules": plain(payments.RULES_FULL), "ruleVersion": payments.RULES_VERSION,
            "accepted": payments._accepted(user), "support": payments.ADMIN_TG,
        })

    async def update_my_contact(request):
        data = await object_body(request)
        email = normalize_contact_email(data.get("email"))
        if not email:
            raise WorkflowError("Введите корректный email.")
        user = request["telegram_id"]
        save_contact_email(user, email)
        synced = 0
        async with panel_session(config) as panel:
            owned = [row for row in await client_records(panel) if telegram_id(row) == user]
            for row in owned:
                updated_comment = merge_comment_email(row.get("comment") or "", email)
                await update_client_fields(panel, row, comment=updated_comment)
                synced += 1
        return web.json_response({"contactEmail": email, "synced": synced})

    async def request_access(request):
        data = await object_body(request)
        name = data.get("name")
        devices = data.get("devices")
        days = data.get("days")
        contact_email = normalize_contact_email(data.get("email"))
        name = name.strip() if isinstance(name, str) else ""
        if not re.fullmatch(r"[A-Za-z .'-]{2,48}", name) or not re.search(r"[A-Za-z]", name):
            raise WorkflowError("Введите имя латиницей (от 2 до 48 знаков).")
        if not contact_email:
            raise WorkflowError("Введите корректный email.")
        if type(devices) is not int or devices not in (1, 2, 3, 5):
            raise WorkflowError("Выберите число устройств.")
        terms = {30:"1 месяц",90:"3 месяца",180:"6 месяцев",365:"1 год",0:"Бессрочно"}
        if type(days) is not int or days not in terms:
            raise WorkflowError("Выберите срок подписки.")
        user = request["telegram_id"]
        try:
            with database() as connection:
                row = connection.execute(
                    "INSERT INTO miniapp_access_requests(telegram_id,name,devices,created_at,requested_days,contact_email) VALUES (?,?,?,?,?,?)",
                    (user, name.strip(), devices, int(time.time()), days, contact_email),
                )
                identifier = row.lastrowid
        except sqlite3.IntegrityError:
            raise WorkflowError("У вас уже есть открытая заявка.", 409)
        save_contact_email(user, contact_email)
        delivered = await notify_admins(
            f"Новая заявка №{identifier} на доступ: {name.strip()}, email: {contact_email}, устройств: {devices}. Срок: {terms[days]}."
        )
        return web.json_response({"id": identifier, "notified": delivered}, status=201)

    async def admin_queue(request):
        with database() as connection:
            rows = connection.execute(
                "SELECT * FROM miniapp_access_requests ORDER BY status IN ('pending','applying') DESC,id DESC LIMIT 50"
            ).fetchall()
            charges = connection.execute(
                "SELECT * FROM payments ORDER BY status IN ('claimed','applying') DESC,id DESC LIMIT 50"
            ).fetchall()
        return web.json_response({"requests": [{**dict(row), "suggested_name": suggested_access_name(row)} for row in rows],
                                  "payments": [payment_view(row) for row in charges]})

    async def decide_access(request):
        identifier = int(request.match_info["id"])
        data = await object_body(request)
        with database() as connection:
            row = connection.execute("SELECT * FROM miniapp_access_requests WHERE id=?", (identifier,)).fetchone()
        if row and row["status"] == "applying" and data.get("action") == "reconcile":
            async with panel_session(config) as panel:
                exists = any(item.get("email") == row["email"] and telegram_id(item) == row["telegram_id"]
                             for item in await client_records(panel))
            status = "approved" if exists else "pending"
            if not access_status(identifier, "applying", status):
                raise WorkflowError("Статус заявки уже изменился.", 409)
            if exists:
                await notify(row["telegram_id"], f"Заявка №{identifier} одобрена. Откройте «Мои подписки».")
            return web.json_response({"status": status})
        if not row or row["status"] != "pending":
            raise WorkflowError("Заявка уже обработана или требует сверки.", 409)
        user = row["telegram_id"]
        if data.get("action") == "reject":
            if not access_status(identifier, "pending", "rejected"):
                raise WorkflowError("Заявка уже обработана.", 409)
            await notify(user, f"Заявка №{identifier} отклонена.")
            return web.json_response({"status": "rejected"})

        days, devices, group = (data.get(key) for key in ("days", "devices", "group"))
        inbound_ids = data.get("inbounds", [data.get("inbound")])
        if (not isinstance(inbound_ids, list) or not inbound_ids
                or not all(type(inbound) is int and inbound > 0 for inbound in inbound_ids)):
            raise WorkflowError("Выберите хотя бы один инбаунд.")
        inbound_ids = list(dict.fromkeys(inbound_ids))
        if (data.get("action") != "approve"
            or type(days) is not int or days not in (0, 7, 30, 90, 180, 365)
            or type(devices) is not int or devices not in (0, 1, 2, 3, 5) or not isinstance(group, str)):
            raise WorkflowError("Проверьте параметры доступа.")
        email = data.get("email", suggested_access_name(row))
        email = email.strip() if isinstance(email, str) else ""
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,99}", email):
            raise WorkflowError("Введите имя записи латиницей. Допустимы цифры и знаки _, ., @, -.")
        if "contactEmail" in data:
            contact_email = normalize_contact_email(data.get("contactEmail"))
            if contact_email is None:
                raise WorkflowError("Введите корректный email.")
        else:
            contact_email = (row["contact_email"] or "") or get_contact_email(user)
        async with panel_session(config) as panel:
            inbounds = await panel.get_inbounds(raise_on_error=True)
            groups = await panel.get_client_groups()
            available = {item["id"] for item in inbounds if item.get("enable")}
            if (group and group not in groups) or not set(inbound_ids).issubset(available):
                raise WorkflowError("Инбаунд или группа недоступны.")
            if any((item.get("email") or "").casefold() == email.casefold() for item in await client_records(panel)):
                raise WorkflowError("Запись с таким именем уже существует в 3x-ui.", 409)
            if not access_status(identifier, "pending", "applying", email):
                raise WorkflowError("Заявка уже обрабатывается.", 409)
            uid = await panel.add_client(inbound_ids[0], email, traffic_gb=config.DEFAULT_TRAFFIC_GB,
                                         expire_days=days, tg_id=user, limit_ip=devices, group=group,
                                         inbound_ids=inbound_ids, comment=contact_email)
            if not uid:
                raise WorkflowError("Панель не подтвердила создание. Сверьте запись перед повтором.", 502)
        if contact_email:
            save_contact_email(user, contact_email)
        access_status(identifier, "applying", "approved")
        await notify(user, f"Заявка №{identifier} одобрена. Ссылка доступна в разделе «Мои подписки».")
        return web.json_response({"status": "approved"})

    async def rules_accept(request):
        data = await object_body(request)
        if data.get("version") != payments.RULES_VERSION:
            raise WorkflowError("Версия правил изменилась. Откройте их заново.", 409)
        payments._accept(request["telegram_id"])
        return web.json_response({"accepted": True})

    async def begin_payment(request):
        user = request["telegram_id"]
        identifier = int(request.match_info["id"])
        async with panel_session(config) as panel:
            row = select_owned(await client_records(panel), identifier, user)
            detail = await client_detail(panel, row)
        if not payments._accepted(user):
            raise WorkflowError("Сначала примите правила клуба.", 409)
        if not payments.PAY_PHONE:
            raise WorkflowError("Оплата пока не настроена. Напишите администратору.", 409)
        client_uuid = row.get("uuid")
        inbounds = detail.get("inboundIds") or []
        if not client_uuid or not inbounds or not row.get("expiryTime"):
            raise WorkflowError("Для этой записи оплата продления недоступна.", 409)
        now = int(time.time())
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM payments WHERE tg_id=? AND client_uuid=? AND status IN ('pending','claimed','applying') "
                "ORDER BY id DESC LIMIT 1", (user, client_uuid),
            ).fetchone()
            if existing is None:
                cursor = connection.execute(
                    "INSERT INTO payments (tg_id, username, client_uuid, inbound_id, email, amount, period_days, "
                    "status, rules_version, created_at, updated_at) VALUES (?,?,?,?,?,?,?,'pending',?,?,?)",
                    (user, "", client_uuid, inbounds[0], row.get("email"), payments.CLUB_FEE,
                     payments.CLUB_PERIOD_DAYS, payments.RULES_VERSION, now, now),
                )
                existing = connection.execute("SELECT * FROM payments WHERE id=?", (cursor.lastrowid,)).fetchone()
        return web.json_response({**payment_view(existing), "phone": payments.PAY_PHONE, "bank": payments.PAY_BANK,
                                  "recipient": payments.PAY_NAME, "reference": f"Взнос {existing['id']}"})

    async def payment_details(request):
        identifier = int(request.match_info["id"])
        row = payments._payment(identifier)
        if not row or row["tg_id"] != request["telegram_id"]:
            raise WorkflowError("Платёж не найден.", 404)
        result = payment_view(row)
        if row["status"] == "pending" and payments.PAY_PHONE:
            result.update(phone=payments.PAY_PHONE, bank=payments.PAY_BANK,
                          recipient=payments.PAY_NAME, reference=f"Взнос {row['id']}")
        return web.json_response(result)

    async def payment_action(request):
        identifier = int(request.match_info["id"])
        data = await object_body(request)
        row = payments._payment(identifier)
        if not row or row["tg_id"] != request["telegram_id"]:
            raise WorkflowError("Платёж не найден.", 404)
        status = {"claim": "claimed", "cancel": "cancelled"}.get(data.get("action"))
        if not status:
            raise WorkflowError("Неизвестное действие.")
        if not payments._set_status(identifier, status, ("pending",)):
            raise WorkflowError("Этот платёж уже обработан.", 409)
        if status == "claimed":
            await notify_admins(f"Взнос №{identifier} ожидает проверки. Сумма: {row['amount']} ₽.")
        return web.json_response({"status": status})

    async def decide_payment(request):
        identifier = int(request.match_info["id"])
        data = await object_body(request)
        row = payments._payment(identifier)
        if row and row["status"] == "applying" and data.get("action") == "reconcile":
            target = row["new_expiry"]
            async with panel_session(config) as panel:
                record = next((item for item in await client_records(panel) if item.get("uuid") == row["client_uuid"]
                               and telegram_id(item) == row["tg_id"]), None)
            if not record or not target or record.get("expiryTime") != target or not record.get("enable"):
                raise WorkflowError("Срок в панели отличается от ожидаемого. Требуется ручная сверка.", 409)
            if not payments._set_status(identifier, "applied", ("applying",)):
                raise WorkflowError("Статус платежа уже изменился.", 409)
            await notify(row["tg_id"], f"Взнос №{identifier} подтверждён.")
            return web.json_response({"status": "applied"})
        if not row or row["status"] != "claimed":
            raise WorkflowError("Платёж не ожидает решения.", 409)
        user = row["tg_id"]
        if data.get("action") == "reject":
            if not payments._set_status(identifier, "rejected", ("claimed",)):
                raise WorkflowError("Платёж уже обработан.", 409)
            await notify(user, f"Взнос №{identifier} не подтверждён. Если перевод выполнен, напишите администратору.")
            return web.json_response({"status": "rejected"})
        if data.get("action") != "approve":
            raise WorkflowError("Неизвестное действие.")
        async with panel_session(config) as panel:
            records = await client_records(panel)
            record = next((item for item in records if item.get("uuid") == row["client_uuid"]
                           and telegram_id(item) == user), None)
            if not record or not record.get("expiryTime"):
                raise WorkflowError("Учётная запись не найдена или требует ручной сверки.", 409)
            expiry = max(record["expiryTime"], int(time.time() * 1000)) + row["period_days"] * DAY_MS
            if not payments._set_status(identifier, "applying", ("claimed",), new_expiry=expiry):
                raise WorkflowError("Платёж уже обрабатывается.", 409)
            await update_client_fields(panel, record, expiryTime=expiry, enable=True)
        payments._set_status(identifier, "applied", ("applying",))
        await notify(user, f"Взнос №{identifier} подтверждён. Новый срок подписки указан в приложении.")
        return web.json_response({"status": "applied", "expiry": expiry})

    async def client_action(request):
        identifier = int(request.match_info["id"])
        data = await object_body(request)
        action = data.get("action")
        async with panel_session(config) as panel:
            records = await client_records(panel)
            row = record_for(records, identifier)
            if not row:
                raise WorkflowError("Запись не найдена.", 404)
            value = data.get("value")
            if action == "limit" and type(value) is int and value in (0, 1, 2, 3, 5):
                await update_client_fields(panel, row, limitIp=value)
            elif action == "group" and isinstance(value, str) and (not value or value in await panel.get_client_groups()):
                await update_client_fields(panel, row, group=value)
            elif action == "contact_email":
                email = normalize_contact_email(value)
                if email is None:
                    raise WorkflowError("Введите корректный email.")
                owner = telegram_id(row)
                targets = [item for item in records if telegram_id(item) == owner] if owner > 0 else [row]
                for target in targets:
                    updated_comment = merge_comment_email(target.get("comment") or "", email)
                    await update_client_fields(panel, target, comment=updated_comment)
                if owner > 0:
                    save_contact_email(owner, email)
                return web.json_response({"ok": True, "contactEmail": email})
            elif action == "enabled" and type(value) is bool:
                await update_client_fields(panel, row, enable=value)
            elif action == "term" and type(value) is int and value in (0, 1, 3, 6, 12):
                expiry = expiry_for_months(value, datetime.now(ZoneInfo("Europe/Moscow")))
                await update_client_fields(panel, row, expiryTime=expiry)
                return web.json_response({"ok": True, "expiryTime": expiry})
            elif action == "expiry" and type(value) is int and int(time.time() * 1000) < value < int(time.time() * 1000) + 10 * 365 * DAY_MS:
                await update_client_fields(panel, row, expiryTime=value)
            elif action in ("attach", "detach") and type(value) is int:
                detail = await client_detail(panel, row)
                attached = value in (detail.get("inboundIds") or ())
                inbounds = await panel.get_inbounds(raise_on_error=True)
                if not any(item["id"] == value and (attached or item.get("enable")) for item in inbounds):
                    raise WorkflowError("Инбаунд недоступен.")
                await set_profile_attached(panel, row, value, action == "attach")
            elif action == "reset" and data.get("confirm") is True:
                await reset_traffic(panel, row)
            elif action == "delete" and data.get("confirm") is True:
                await delete_client_record(panel, row)
            else:
                raise WorkflowError("Проверьте параметры операции.")
        return web.json_response({"ok": True})

    async def server_view(request):
        system, stats = await asyncio.gather(server_stats._collect_system_stats(),
                                             server_stats._collect_panel_stats(config))
        async with panel_session(config) as panel:
            inbounds = await panel.get_inbounds(raise_on_error=True)
            subscriptions = {}
            for record in await client_records(panel):
                owner, sub = telegram_id(record), subscription_id(record)
                if owner and sub:
                    subscriptions.setdefault(owner, set()).add(sub)
        top = sorted(({
            "email": row.get("email"), "inbound": inbound.get("remark") or f"Инбаунд {inbound['id']}",
            "inboundId": inbound["id"], "up": row.get("up", 0), "down": row.get("down", 0),
            "bytes": row.get("up", 0) + row.get("down", 0), "enabled": row.get("enable", True),
            "online": bool(row.get("lastOnline") and int(time.time() * 1000) - row["lastOnline"] < 180000),
        } for inbound in inbounds for row in (inbound.get("clientStats") or [])), key=lambda row: row["bytes"], reverse=True)
        return web.json_response({"summary": plain(server_stats._build_message(system, stats)),
                                  "sampledAt": int(time.time() * 1000),
                                  "resources": {
                                      "cpu": system["cpu_pct"], "memory": system["mem_pct"], "disk": system["disk_pct"],
                                      "memoryUsed": system["mem_used"], "memoryTotal": system["mem_total"],
                                      "diskUsed": system["disk_used"], "diskTotal": system["disk_total"],
                                      "cores": system["cpu_count"], "uptime": system["uptime"],
                                  },
                                  "inbounds": [{"id": row["id"], "name": row["remark"], "protocol": row["protocol"],
                                                "port": row["port"], "enabled": row["enable"], "clients": row["clients"]}
                                               for row in stats["inbounds"]],
                                  "traffic": [row for row in top if row["bytes"]],
                                  "subscriptions": {"clients": len(subscriptions),
                                                    "multiple": sum(len(ids) > 1 for ids in subscriptions.values()),
                                                    "total": sum(map(len, subscriptions.values()))}})

    async def server_action(request):
        data = await object_body(request)
        if data.get("confirm") is not True:
            raise WorkflowError("Подтвердите операцию.")
        async with server_lock:
            if data.get("action") == "xray":
                async with panel_session(config) as panel:
                    response = await panel._request("POST", "/panel/api/server/restartXrayService")
                if not isinstance(response, dict) or not response.get("success"):
                    raise WorkflowError("Панель не подтвердила перезапуск Xray.", 502)
            elif data.get("action") == "panel":
                await systemctl("restart")
            else:
                raise WorkflowError("Неизвестная операция.")
        return web.json_response({"ok": True})

    async def backup(request):
        async with server_lock:
            content = await asyncio.to_thread(database_backup)
        return web.Response(body=content, content_type="application/octet-stream",
                            headers={"Content-Disposition": 'attachment; filename="x-ui-backup.db"'})

    async def restore(request):
        if request.headers.get("X-Confirm-Restore") != "yes":
            raise WorkflowError("Подтвердите восстановление.")
        if request.content_type != "application/octet-stream":
            raise WorkflowError("Выберите резервную копию базы.")
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "upload.db"
            size = 0
            with source.open("wb") as stream:
                async for chunk in request.content.iter_chunked(65536):
                    size += len(chunk)
                    if size > RESTORE_LIMIT:
                        raise WorkflowError("Размер файла превышает 12 МБ.", 413)
                    stream.write(chunk)
            async with server_lock:
                try:
                    incoming, live = await asyncio.gather(asyncio.to_thread(schema, source), asyncio.to_thread(schema, DB_PATH))
                except sqlite3.Error:
                    raise WorkflowError("Файл не является резервной копией SQLite.")
                if not incoming or incoming != live:
                    raise WorkflowError("Структура резервной копии отличается от действующей базы 3x-ui.")
                snapshot = Path(folder) / "original.db"
                await systemctl("stop")
                try:
                    await asyncio.to_thread(sqlite_copy, DB_PATH, snapshot)
                    try:
                        await asyncio.to_thread(sqlite_copy, source, DB_PATH)
                        await systemctl("start")
                    except (Exception, asyncio.CancelledError):
                        await systemctl("stop")
                        await asyncio.to_thread(sqlite_copy, snapshot, DB_PATH)
                        await systemctl("start")
                        raise
                finally:
                    await systemctl("start")
        return web.json_response({"ok": True})

    async def broadcast_recipients():
        async with panel_session(config) as panel:
            records = await client_records(panel)
        people = {}
        now = int(time.time() * 1000)
        for row in records:
            user = telegram_id(row)
            if user <= 0 or user in config.ADMIN_IDS:
                continue
            expiry = row.get("expiryTime") or 0
            status = "disabled" if not row.get("enable", True) else "expired" if 0 < expiry <= now else "active"
            people.setdefault(user, []).append({
                "name": row.get("email") or "", "group": row.get("group") or "", "status": status,
            })
        return [
            {"id": user, "records": sorted(rows, key=lambda row: row["name"].casefold())}
            for user, rows in people.items()
        ]

    async def broadcast_view(request):
        people = await broadcast_recipients()
        people.sort(key=lambda person: (person["records"][0]["name"].casefold(), person["id"]))
        return web.json_response({"text": plain(club.ANNOUNCEMENT), "recipients": len(people), "people": people})

    broadcast_result = {"status": "idle"}

    def announcement_content(data):
        default = plain(club.ANNOUNCEMENT)
        text = data.get("text", default)
        if not isinstance(text, str) or not text.strip() or len(text) > 4096:
            raise WorkflowError("Введите текст сообщения длиной от 1 до 4096 символов.")
        if text == default:
            return club.ANNOUNCEMENT, "HTML"
        return text.strip(), None

    async def send_announcement(user, content):
        text, parse_mode = content
        await bot.send_message(user, text, reply_markup=club._announcement_kb(), parse_mode=parse_mode)

    async def run_broadcast(recipients, content):
        async with broadcast_lock:
            remaining = set(recipients)
            try:
                for user in recipients:
                    sent = False
                    for attempt in range(2):
                        try:
                            await send_announcement(user, content)
                            sent = True
                            break
                        except TelegramRetryAfter as error:
                            if attempt == 0:
                                await asyncio.sleep(error.retry_after + 1)
                        except TelegramAPIError:
                            break
                        except Exception:
                            logger.exception("Mini App broadcast delivery error")
                            break
                    remaining.remove(user)
                    if sent:
                        broadcast_result["delivered"] += 1
                    else:
                        broadcast_result["failed"].append(user)
                    await asyncio.sleep(0.1)
            finally:
                broadcast_result.update(status="interrupted" if remaining else "done", unsent=len(remaining))

    async def broadcast_send(request):
        data = await object_body(request)
        if not bot or data.get("confirm") is not True:
            raise WorkflowError("Подтвердите отправку.")
        content = announcement_content(data)
        selected = data.get("recipientIds")
        if not isinstance(selected, list) or not selected or not all(type(user) is int and user > 0 for user in selected):
            raise WorkflowError("Выберите получателей.")
        recipients = sorted(set(selected))
        eligible = {person["id"] for person in await broadcast_recipients()}
        if not set(recipients).issubset(eligible):
            raise WorkflowError("Список доступных получателей изменился. Откройте раздел заново.", 409)
        if broadcast_result["status"] == "running":
            raise WorkflowError("Рассылка уже выполняется.", 409)
        broadcast_result.update(status="running", delivered=0, total=len(recipients), failed=[], unsent=0)
        task = asyncio.create_task(run_broadcast(recipients, content))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return web.json_response(broadcast_result, status=202)

    async def broadcast_status(request):
        return web.json_response(broadcast_result)

    tasks = set()

    async def stop_tasks(_app):
        for task in tuple(tasks):
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def start_traffic(_app):
        if bot:
            task = asyncio.create_task(collect_subscription_traffic())
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    app.on_startup.append(start_traffic)
    app.on_cleanup.append(stop_tasks)
    app.add_routes([
        web.get("/api/profile", profile),
        web.get("/api/me/subscriptions", subscriptions),
        web.post("/api/me/contact", update_my_contact),
        web.post("/api/me/requests", request_access),
        web.post("/api/me/rules", rules_accept),
        web.post(r"/api/me/subscriptions/{id:\d+}/payment", begin_payment),
        web.get(r"/api/me/payments/{id:\d+}", payment_details),
        web.post(r"/api/me/payments/{id:\d+}", payment_action),
        web.get("/api/queue", admin_queue),
        web.post(r"/api/queue/requests/{id:\d+}", decide_access),
        web.post(r"/api/queue/payments/{id:\d+}", decide_payment),
        web.post(r"/api/clients/{id:\d+}/actions", client_action),
        web.get("/api/server", server_view),
        web.post("/api/server", server_action),
        web.get("/api/server/backup", backup),
        web.post("/api/server/restore", restore),
        web.get("/api/broadcast", broadcast_view),
        web.post("/api/broadcast", broadcast_send),
        web.get("/api/broadcast/status", broadcast_status),
    ])
