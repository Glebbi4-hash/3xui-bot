"""Client-first menus for administrators."""

import io
import logging
from datetime import datetime
from hashlib import sha256
from time import time
from zoneinfo import ZoneInfo

import qrcode
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import Config
from handlers.club import ANNOUNCEMENT, broadcast_preview
from handlers.payments import payment_summary
from keyboards import main_menu
from services.client_directory import (
    client_detail, client_records, delete_client_record, grouped_clients,
    grouped_subscriptions, panel_session, reset_traffic, set_profile_attached,
    update_client_fields,
)
from services.subscriptions import subscription_id, telegram_id
from utils import AdminMiddleware

logger = logging.getLogger(__name__)
router = Router()
router.message.middleware(AdminMiddleware())
router.callback_query.middleware(AdminMiddleware())
router.callback_query.filter(F.message.chat.type == "private")
PAGE_SIZE = 8
DEVICE_LIMITS = (1, 2, 3, 5, 0)
DAY_MS = 86_400_000


class ClientSearch(StatesGroup):
    waiting_query = State()


def keyboard(rows):
    builder = InlineKeyboardBuilder()
    for row in rows:
        builder.row(*(InlineKeyboardButton(text=label, callback_data=data) for label, data in row))
    return builder.as_markup()


def back(target):
    return [("◀️ Назад", target)]


def record_label(record):
    return str(record.get("email") or f"Запись {record['id']}")[:72]


def status(records):
    enabled = [row for row in records if row.get("enable", True)]
    if not enabled:
        return "⚪ Приостановлена"
    now = int(time() * 1000)
    if all(0 < row.get("expiryTime", 0) <= now for row in enabled):
        return "🟠 Срок истёк"
    return "🟢 Активна"


def device_label(value):
    return f"{value} уст." if value else "Без лимита"


def date_label(value):
    if value < 0:
        return "с первого подключения"
    if not value:
        return "бессрочно"
    return datetime.fromtimestamp(value / 1000, ZoneInfo("Europe/Moscow")).strftime("%d.%m.%Y")


def find_group(groups, record_id):
    return next((rows for rows in groups if any(row["id"] == record_id for row in rows)), None)


async def render(message, text, rows, *, edit=True, parse_mode=None):
    try:
        if edit and not getattr(message, "photo", None):
            return await message.edit_text(text, reply_markup=keyboard(rows), parse_mode=parse_mode)
        if edit:
            await message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc):
            return
        raise
    return await message.answer(text, reply_markup=keyboard(rows), parse_mode=parse_mode)


async def client_list(message, state, config, *, edit=False, page=None):
    data = await state.get_data()
    query = data.get("directory_query", "")
    group_filter = data.get("directory_group")
    page = data.get("directory_page", 0) if page is None else page
    controls = [
        [("🔍 Поиск", "ac:search"), ("🏷 Группы", "ac:groups")],
        [("➕ Добавить клиента", "ac:add")],
        [("📨 Заявки и платежи", "ac:ops"), ("📢 Рассылки", "ac:club")],
        [("⚙️ Серверы", "menu:main")],
    ]
    try:
        async with panel_session(config) as panel:
            groups = grouped_clients(await client_records(panel))
    except RuntimeError:
        logger.warning("Client directory unavailable", exc_info=True)
        return await render(message, "Не удалось открыть список клиентов 3x-ui.", [
            [("🔄 Повторить", "ac:list")], controls[-1],
        ], edit=edit)

    if group_filter is not None:
        groups = [rows for rows in groups if any(
            (row.get("group") or "") == group_filter for row in rows
        )]

    aliases = data.get("directory_aliases", {})
    if query:
        groups = [rows for rows in groups if any(
            query in f"{row.get('email', '')} {row.get('comment', '')} {telegram_id(row) or ''}"
            f" {aliases.get(str(telegram_id(row)), '')}".casefold()
            for row in rows
        )]
    last = max(0, (len(groups) - 1) // PAGE_SIZE)
    page = max(0, min(page, last))
    await state.update_data(directory_page=page)
    rows = []
    for group in groups[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
        first = group[0]
        label = aliases.get(str(telegram_id(first))) or record_label(first)
        count = sum(bool(subscription_id(sub[0])) for sub in grouped_subscriptions(group))
        rows.append([(f"{status(group).split()[0]} {label[:46]} · подписок: {count}",
                      f"ac:client:{first['id']}")])
    navigation = []
    if page:
        navigation.append(("◀️ Предыдущая", f"ac:list:{page - 1}"))
    if page < last:
        navigation.append(("Следующая ▶️", f"ac:list:{page + 1}"))
    if navigation:
        rows.append(navigation)
    if query:
        rows.append([("Сбросить поиск", "ac:clear")])
    title = f"👥 Клиенты · {len(groups)}\nСтраница {page + 1}/{last + 1}"
    if query:
        title += f"\nПоиск: {query}"
    if group_filter is not None:
        title += f"\nГруппа: {group_filter or 'Без группы'}"
    if not groups:
        title += "\nКлиенты не найдены."
    return await render(message, title, rows + controls, edit=edit)


@router.callback_query((F.data == "ac:groups") | F.data.startswith("ac:group:"))
async def choose_group(callback: CallbackQuery, state: FSMContext, config: Config):
    await callback.answer()
    await state.set_state(None)
    if callback.data == "ac:group:all":
        await state.update_data(directory_group=None)
        return await client_list(callback.message, state, config, edit=True, page=0)

    if callback.data == "ac:groups":
        try:
            async with panel_session(config) as panel:
                records = await client_records(panel)
        except RuntimeError:
            logger.warning("Client groups unavailable", exc_info=True)
            return await render(callback.message, "Не удалось получить группы 3x-ui.", [back("ac:list")])
        names = sorted({row.get("group") or "" for row in records}, key=str.casefold)
        choices = {sha256(name.encode()).hexdigest()[:24]: name for name in names}
        await state.update_data(directory_group_choices=choices)
        selected = (await state.get_data()).get("directory_group")
        rows = [[("✓ Все группы" if selected is None else "Все группы", "ac:group:all")]]
        for key, name in choices.items():
            label = name or "Без группы"
            rows.append([(f"✓ {label}" if name == selected else label, f"ac:group:{key}")])
        return await render(callback.message, "🏷 Фильтр по группам 3x-ui", rows + [back("ac:list")])

    key = callback.data.removeprefix("ac:group:")
    choices = (await state.get_data()).get("directory_group_choices", {})
    if key not in choices:
        return await render(callback.message, "Откройте список групп заново.", [
            [("Группы", "ac:groups")], back("ac:list"),
        ])
    await state.update_data(directory_group=choices[key])
    return await client_list(callback.message, state, config, edit=True, page=0)


@router.message(ClientSearch.waiting_query, F.chat.type == "private", F.text, ~F.text.startswith("/"))
async def search_input(message: Message, state: FSMContext, config: Config):
    await state.set_state(None)
    await state.update_data(directory_query=message.text.strip().casefold()[:100])
    await client_list(message, state, config, page=0)


@router.callback_query((F.data == "menu:main") | F.data.in_({"ac:add", "ac:ops", "ac:club", "ac:payments", "ac:preview", "ac:broadcast", "ac:search", "ac:clear"}) | F.data.startswith("ac:list"))
async def navigate(callback: CallbackQuery, state: FSMContext, config: Config):
    await callback.answer()
    screen = callback.data
    message = callback.message
    await state.set_state(None)
    if screen == "menu:main":
        builder = InlineKeyboardBuilder.from_markup(main_menu())
        builder.row(InlineKeyboardButton(text="◀️ Назад к клиентам", callback_data="ac:list"))
        await message.edit_text("⚙️ Серверы", reply_markup=builder.as_markup())
    elif screen == "ac:search":
        await state.set_state(ClientSearch.waiting_query)
        await render(message, "Введите имя записи, Telegram ID или известный боту @username.", [back("ac:list")])
    elif screen == "ac:ops":
        await render(message, "📨 Заявки приходят отдельными сообщениями.", [
            [("Последние платежи", "ac:payments")], back("ac:list"),
        ])
    elif screen == "ac:payments":
        await render(message, payment_summary(), [back("ac:ops")], parse_mode="HTML")
    elif screen == "ac:club":
        await render(message, "📢 Рассылки", [
            [("Предпросмотр текста", "ac:preview")],
            [("Подготовить рассылку", "ac:broadcast")],
            back("ac:list"),
        ])
    elif screen == "ac:preview":
        await render(message, ANNOUNCEMENT, [back("ac:club")], parse_mode="HTML")
    elif screen == "ac:broadcast":
        try:
            text, markup = await broadcast_preview(config, back_to="ac:club")
        except RuntimeError:
            return await render(message, "Список получателей сейчас недоступен.", [back("ac:club")])
        await message.edit_text(text, reply_markup=markup, parse_mode="HTML")
    elif screen == "ac:add":
        try:
            async with panel_session(config) as panel:
                inbounds = await panel.get_inbounds(raise_on_error=True)
        except RuntimeError:
            return await render(message, "Не удалось получить инбаунды.", [back("ac:list")])
        rows = [[(str(inbound.get("remark") or f"Инбаунд {inbound['id']}")[:64],
                  f"clients:add:{inbound['id']}")] for inbound in inbounds if inbound.get("enable")]
        await render(message, "➕ Добавить клиента\nВыберите профиль для новой записи.", rows + [back("ac:list")])
    else:
        if screen == "ac:clear":
            await state.update_data(directory_query="")
        _, _, page = screen.partition("ac:list:")
        await client_list(message, state, config, edit=True, page=int(page) if page.isdigit() else None)


async def client_card(callback, state, group, notice=""):
    first = group[0]
    owner = telegram_id(first)
    name = record_label(first)
    identity = f"Telegram ID: {owner}" if owner > 0 else "Telegram не привязан"
    if owner > 0:
        try:
            chat = await callback.bot.get_chat(owner)
            name = chat.full_name or name
            if chat.username:
                identity += f" · @{chat.username}"
            aliases = (await state.get_data()).get("directory_aliases", {})
            aliases[str(owner)] = f"{name} @{chat.username}" if chat.username else name
            await state.update_data(directory_aliases=aliases)
        except TelegramAPIError:
            pass
    rows = []
    for sub in grouped_subscriptions(group):
        record = sub[0]
        label = "Подписка" if subscription_id(record) else "Доступ"
        rows.append([(f"{status(sub).split()[0]} {label} · {record_label(record)[:44]}", f"ac:sub:{record['id']}")])
    await render(callback.message, f"{notice}{name}\n{identity}\n\nВыберите подписку или доступ.",
                 rows + [back("ac:list")])


async def subscription_card(message, group, sub, notice=""):
    record = sub[0]
    sid = record["id"]
    limits = ", ".join(device_label(value) for value in sorted({row.get("limitIp", 0) for row in sub}))
    dates = ", ".join(date_label(value) for value in sorted({row.get("expiryTime", 0) for row in sub}))
    rows = [
        [("🔌 Инбаунды и доступы", f"ac:profiles:{sid}")],
        [("📱 Изменить лимит устройств", f"ac:devices:{sid}")],
        [("🔗 Ссылка и QR подписки", f"ac:link:{sid}")],
        [("⏳ Продлить", f"ac:renew:{sid}")],
        [("⏸ Приостановить доступ", f"ac:pause:{sid}")],
        back(f"ac:client:{group[0]['id']}"),
    ]
    if not subscription_id(record):
        rows.pop(2)
    await render(message, f"{notice}{record_label(record)}\n{status(sub)}\n"
                 f"Срок: {dates}\nЛимит: {limits}", rows)


async def records_action(panel, rows, changes):
    succeeded = 0
    for row in rows:
        try:
            fields = changes(row)
            if fields:
                await update_client_fields(panel, row, **fields)
                row.update(fields)
        except (RuntimeError, ValueError):
            logger.warning("Could not update a subscription record", exc_info=True)
        else:
            succeeded += 1
    return f"Обработано записей: {succeeded}/{len(rows)}.\n\n"


async def profiles_card(message, panel, sub, record_id, notice=""):
    record = next(row for row in sub if row["id"] == record_id)
    detail = await client_detail(panel, record)
    attached = set(detail.get("inboundIds") or [])
    inbounds = await panel.get_inbounds(raise_on_error=True)
    rows = []
    for inbound in inbounds:
        inbound_id = inbound["id"]
        bound = inbound_id in attached
        if not bound and not inbound.get("enable"):
            continue
        label = str(inbound.get("remark") or f"Инбаунд {inbound_id}")[:38]
        row = [(f"{'Отключить' if bound else 'Подключить'} · {label}",
                f"ac:bind:{record_id}:{inbound_id}:{0 if bound else 1}")]
        if bound and record.get("uuid") and inbound.get("protocol") in ("vless", "vmess"):
            row.append(("Ссылка", f"ac:profilelink:{record_id}:{inbound_id}"))
        rows.append(row)
    rows.extend([
        [("Сбросить трафик", f"ac:reset:{record_id}")],
        [("Удалить запись", f"ac:delete:{record_id}")],
        back(f"ac:profiles:{sub[0]['id']}" if len(sub) > 1 else f"ac:sub:{sub[0]['id']}"),
    ])
    await render(message, f"{notice}🔌 Инбаунды · {record_label(record)}", rows)


@router.callback_query(F.data.regexp(r"^ac:(client|sub|devices|limit|pause|suspend|renew|extend|apply|profiles|record|bind|profilelink|profileqr|link|qr|reset|delete|remove):[0-9]+(?::[0-9]+)*$"))
async def edit_client(callback: CallbackQuery, state: FSMContext, config: Config):
    await callback.answer()
    _, action, number, *params = callback.data.split(":")
    record_id = int(number)
    message = callback.message
    try:
        async with panel_session(config) as panel:
            group = find_group(grouped_clients(await client_records(panel)), record_id)
            if not group:
                return await render(message, "Запись не найдена в панели.", [back("ac:list")])
            if action == "client":
                return await client_card(callback, state, group)
            sub = find_group(grouped_subscriptions(group), record_id)
            return await subscription_action(action, params, message, panel, group, sub, record_id, config)
    except (RuntimeError, ValueError):
        logger.warning("Client directory action failed", exc_info=True)
        target = "ac:list" if action in ("client", "sub") else f"ac:sub:{record_id}"
        await render(message, "Панель не подтвердила действие. Сверьте текущее состояние.", [back(target)])


async def subscription_action(action, params, message, panel, group, sub, record_id, config):
    record = next(row for row in sub if row["id"] == record_id)
    sub_target = f"ac:sub:{sub[0]['id']}"
    if action == "sub":
        return await subscription_card(message, group, sub)
    if action == "devices":
        rows = [[(device_label(value), f"ac:limit:{record_id}:{value}")] for value in DEVICE_LIMITS]
        return await render(message, "📱 Выберите лимит устройств для подписки.", rows + [back(sub_target)])
    if action == "limit" and len(params) == 1 and int(params[0]) in DEVICE_LIMITS:
        notice = await records_action(panel, sub, lambda _: {"limitIp": int(params[0])})
        return await subscription_card(message, group, sub, notice)
    if action == "pause":
        return await render(message, "Приостановить доступ по всей выбранной подписке?", [
            [("Подтвердить", f"ac:suspend:{record_id}")], back(sub_target),
        ])
    if action == "suspend":
        notice = await records_action(panel, sub, lambda _: {"enable": False})
        return await subscription_card(message, group, sub, notice)
    if action == "renew":
        rows = [[(f"{days} дней", f"ac:extend:{record_id}:{days}")] for days in (30, 90, 365)]
        return await render(message, "⏳ Выберите срок продления.", rows + [back(sub_target)])
    if action == "extend" and len(params) == 1 and int(params[0]) in (30, 90, 365):
        expiries = [row.get("expiryTime", 0) for row in sub]
        if all(value == 0 for value in expiries):
            return await render(message, "Срок этой подписки бессрочный.", [back(sub_target)])
        target = max(int(time() * 1000), *expiries) + int(params[0]) * DAY_MS
        return await render(message, f"Новый срок: {date_label(target)}", [
            [("Подтвердить", f"ac:apply:{record_id}:{target}")], back(sub_target),
        ])
    if action == "apply" and len(params) == 1:
        target = int(params[0])
        if target <= int(time() * 1000):
            return await render(message, "Выберите срок ещё раз.", [back(f"ac:renew:{record_id}")])
        notice = await records_action(panel, sub, lambda row: (
            {"expiryTime": target} if row.get("expiryTime") and row["expiryTime"] < target else {}
        ))
        return await subscription_card(message, group, sub, notice)
    if action == "profiles" and len(sub) > 1:
        rows = [[(record_label(row), f"ac:record:{row['id']}")] for row in sub]
        return await render(message, "🔌 Выберите запись для управления инбаундами.", rows + [back(sub_target)])
    if action in ("profiles", "record"):
        return await profiles_card(message, panel, sub, record_id)
    if action == "bind" and len(params) == 2 and params[1] in ("0", "1"):
        await set_profile_attached(panel, record, int(params[0]), params[1] == "1")
        return await profiles_card(message, panel, sub, record_id, "Привязка обновлена.\n\n")
    if action == "reset":
        await reset_traffic(panel, record)
        return await profiles_card(message, panel, sub, record_id, "Трафик сброшен.\n\n")
    if action == "delete":
        return await render(message, f"Удалить запись {record_label(record)} из панели?", [
            [("Подтвердить удаление", f"ac:remove:{record_id}")], back(f"ac:record:{record_id}"),
        ])
    if action == "remove":
        await delete_client_record(panel, record)
        return await render(message, "Запись удалена.", [back("ac:list")])
    if action in ("profilelink", "profileqr") and len(params) == 1:
        inbound_id = int(params[0])
        detail = await client_detail(panel, record)
        if inbound_id in (detail.get("inboundIds") or []) and record.get("uuid"):
            profile_target = f"ac:record:{record_id}"
            url = await panel.get_client_link(inbound_id, record["uuid"])
            if url:
                if action == "profileqr":
                    return await send_qr(message, url, profile_target)
                return await render(message, url, [
                    [("QR-код", f"ac:profileqr:{record_id}:{inbound_id}")], back(profile_target),
                ])
    if action in ("link", "qr") and config.SUB_URL and subscription_id(record):
        url = config.SUB_URL + subscription_id(record)
        if action == "qr":
            return await send_qr(message, url, sub_target)
        return await render(message, url, [
            [("QR-код", f"ac:qr:{record_id}")], back(sub_target),
        ])
    return await render(message, "Действие сейчас недоступно.", [back(sub_target)])


async def send_qr(message, url, target):
    buf = io.BytesIO()
    qrcode.make(url).save(buf, format="PNG")
    return await message.answer_photo(
        BufferedInputFile(buf.getvalue(), filename="profile.png"),
        reply_markup=keyboard([back(target)]),
    )
