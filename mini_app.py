"""Administrator endpoints for the Telegram Mini App."""
import hashlib
import hmac
import io
import json
import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web
import qrcode

from services.client_directory import client_detail, client_records, grouped_clients, panel_session
from services.subscriptions import subscription_id, telegram_id
from miniapp_workflows import (
    WorkflowError, all_contact_emails, extract_comment_email, normalize_contact_email,
    register, resolve_contact_email, subscription_usage,
)

PORT = 18791
PUBLIC_URL = os.getenv("MINIAPP_URL", "https://panel.glebbi4.ru/bot-admin/")
DEFAULT_GROUP = "VLESS PRX"
ASSETS = Path(__file__).with_name("miniapp")
logger = logging.getLogger(__name__)


def telegram_user(raw, token, now):
    if not raw or len(raw) > 8192:
        return None
    try:
        pairs = parse_qsl(raw, strict_parsing=True)
        fields = dict(pairs)
        if len(pairs) != len(fields):
            return None
        signature = fields.pop("hash")
        check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
        secret = hmac.digest(b"WebAppData", token.encode(), "sha256")
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        if not -30 <= now - int(fields["auth_date"]) <= 900:
            return None
        user_id = json.loads(fields["user"])["id"]
        return user_id if type(user_id) is int and user_id > 0 else None
    except (ValueError, KeyError, TypeError):
        return None


def public_record(row):
    return {key: row.get(key) for key in ("id", "email", "group", "enable", "expiryTime", "limitIp")}


def subscription_states(records, now_ms):
    best = {}
    for record in records:
        identifier = subscription_id(record)
        if not identifier:
            continue
        expiry = record.get("expiryTime") or 0
        state = 0 if not record.get("enable", True) else 1 if 0 < expiry <= now_ms else 2
        best[identifier] = max(state, best.get(identifier, 0))
    labels = ("paused", "expired", "active")
    return [label for index, label in enumerate(labels) if index in best.values()]


def client_directory_entry(rows, now_ms, contacts=None):
    groups = {}
    for row in rows:
        groups.setdefault(row.get("group") or "", []).append(row)
    return {
        "id": rows[0]["id"], "telegram": telegram_id(rows[0]),
        "contactEmail": resolve_contact_email(rows, contacts),
        "records": [public_record(row) for row in rows],
        "subscriptions": len({subscription_id(row) for row in rows if subscription_id(row)}),
        "status": subscription_states(rows, now_ms),
        "statusByGroup": {name: subscription_states(records, now_ms) for name, records in groups.items()},
    }


def application(config, bot=None):
    @web.middleware
    async def protect(request, handler):
        if request.path.startswith("/api/"):
            user = telegram_user(request.headers.get("X-Telegram-Init-Data"), config.BOT_TOKEN, time.time())
            if user is None:
                return web.json_response({"error": "Откройте приложение заново из Telegram."}, status=401)
            request["telegram_id"] = user
            request["is_admin"] = user in config.ADMIN_IDS
            if not request["is_admin"] and request.path != "/api/profile" and not request.path.startswith("/api/me/"):
                return web.json_response({"error": "Доступно администраторам бота."}, status=403)
        try:
            response = await handler(request)
        except WorkflowError as error:
            response = web.json_response({"error": error.message}, status=error.status)
        except RuntimeError:
            logger.warning("Mini App panel operation failed", exc_info=True)
            response = web.json_response({"error": "Панель 3x-ui не подтвердила запрос."}, status=502)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    async def assets(request):
        name = request.match_info.get("name") or "index.html"
        if name not in (
            "index.html", "app.js", "workflows.js", "style.css", "broadcast-planet.png",
            "clients-gromozeka.png", "queue-govorun.png", "server-robot.png",
            "help-robot.png", "access-robot-govorun.png", "subscriptions-gromozeka.png",
            "onest-cyrillic.woff2", "onest-latin.woff2",
        ):
            raise web.HTTPNotFound()
        return web.FileResponse(ASSETS / name)

    async def directory(request):
        async with panel_session(config) as panel:
            records = await client_records(panel)
            groups = await panel.get_client_groups()
        now_ms = int(time.time() * 1000)
        contacts = all_contact_emails()
        return web.json_response({
            "clients": [client_directory_entry(rows, now_ms, contacts) for rows in grouped_clients(records)],
            "groups": groups,
            "defaultGroup": DEFAULT_GROUP,
        })

    async def card(request):
        client_id = int(request.match_info["id"])
        async with panel_session(config) as panel:
            groups = grouped_clients(await client_records(panel))
            rows = next((rows for rows in groups if any(row["id"] == client_id for row in rows)), [])
            if not rows:
                return web.json_response({"error": "Клиент не найден."}, status=404)
            inbounds = {row["id"]: row.get("remark") for row in await panel.get_inbounds(raise_on_error=True)}
            usage = subscription_usage(rows)
            contacts = all_contact_emails()
            result = []
            for row in rows:
                detail = await client_detail(panel, row)
                sub = subscription_id(row)
                comment = row.get("comment") or ""
                contact_email = extract_comment_email(comment) or contacts.get(telegram_id(row), "")
                result.append({**public_record(row),
                               "contactEmail": contact_email,
                               "comment": comment,
                               "traffic": usage[sub or row["id"]],
                               "inbounds": [{"id": i, "name": inbounds.get(i) or f"Инбаунд {i}"}
                                            for i in detail.get("inboundIds") or []],
                               "subscriptionUrl": config.SUB_URL + sub if config.SUB_URL and sub else None})
        return web.json_response({"records": result})

    async def options(request):
        async with panel_session(config) as panel:
            groups = await panel.get_client_groups()
            inbounds = await panel.get_inbounds(raise_on_error=True)
        return web.json_response({"groups": groups, "inbounds": [
            {"id": row["id"], "name": row.get("remark") or f"Инбаунд {row['id']}"}
            for row in inbounds if row.get("enable")
        ]})

    async def subscription_qr(request):
        record_id = int(request.match_info["id"])
        async with panel_session(config) as panel:
            row = next((row for row in await client_records(panel) if row["id"] == record_id), None)
        if row and not request["is_admin"] and telegram_id(row) != request["telegram_id"]:
            row = None
        sub = subscription_id(row) if row else ""
        if not sub or not config.SUB_URL:
            return web.json_response({"error": "Ссылка подписки недоступна."}, status=404)
        image = io.BytesIO()
        qrcode.make(config.SUB_URL + sub).save(image, format="PNG")
        return web.Response(body=image.getvalue(), content_type="image/png")

    async def create(request):
        try:
            data = await request.json()
            email = data["email"].strip()
            group = data["group"]
            inbound_id = data["inbound"]
            days = data["days"]
            limit = data["limit"]
            valid = (re.fullmatch(r"[^\s\x00-\x1f]{1,100}", email) and isinstance(group, str)
                     and type(inbound_id) is int and type(days) is int and days in (0, 30, 90, 180, 365)
                     and type(limit) is int and limit in (0, 1, 2, 3, 5))
        except (ValueError, TypeError, KeyError, AttributeError):
            valid = False
        if not valid:
            return web.json_response({"error": "Проверьте поля формы."}, status=400)
        contact_email = normalize_contact_email(data.get("contactEmail", ""))
        if contact_email is None:
            return web.json_response({"error": "Введите корректный email."}, status=400)
        async with panel_session(config) as panel:
            groups = await panel.get_client_groups()
            inbounds = await panel.get_inbounds(raise_on_error=True)
            if (group and group not in groups) or not any(
                row["id"] == inbound_id and row.get("enable") for row in inbounds
            ):
                return web.json_response({"error": "Группа или инбаунд изменились. Откройте форму заново."}, status=400)
            if any(row.get("email", "").casefold() == email.casefold() for row in await client_records(panel)):
                return web.json_response({"error": "Запись с таким именем уже существует."}, status=409)
            uid = await panel.add_client(inbound_id, email, expire_days=days, limit_ip=limit, group=group, comment=contact_email)
            if not uid:
                raise RuntimeError("Client creation failed")
        return web.json_response({"email": email}, status=201)

    app = web.Application(middlewares=[protect], client_max_size=16 * 1024)
    app.add_routes([
        web.get("/", assets),
        web.get(r"/{name:app\.js|workflows\.js|style\.css|[a-z-]+\.(?:png|woff2)}", assets),
        web.get("/api/clients", directory), web.get(r"/api/clients/{id:\d+}", card),
        web.get(r"/api/clients/{id:\d+}/qr", subscription_qr),
        web.get(r"/api/me/subscriptions/{id:\d+}/qr", subscription_qr),
        web.get("/api/create-options", options), web.post("/api/clients", create),
    ])
    register(app, config, bot, PUBLIC_URL, public_record)
    return app


async def start(config, bot=None):
    runner = web.AppRunner(application(config, bot), access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", PORT).start()
    except Exception:
        await runner.cleanup()
        raise
    return runner
