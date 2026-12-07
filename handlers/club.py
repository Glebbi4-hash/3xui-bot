"""Рассылка о переходе в закрытый клуб + ревизия доступов пользователя.

Админ:
  /club_test  — прислать объявление только себе (проверка вида и кнопок)
  /club_send  — предпросмотр и подтверждение рассылки всем пользователям с tgId

Пользователь:
  кнопка «🔍 Провести ревизию своих доступов» → список всех учётных записей,
  привязанных к его Telegram ID, со ссылками подписки.
"""
import asyncio
import json
import logging
import os
import time
from html import escape

from aiogram import Router, F
from aiogram.exceptions import TelegramForbiddenError, TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import Config
from services import XUIClient
from services.subscriptions import load_inbounds, subscriptions_by_client

logger = logging.getLogger(__name__)
router = Router()

ADMIN_TG = os.getenv("SUPPORT_USERNAME", "").strip().lstrip("@")
SUPPORT_CONTACT = f"@{escape(ADMIN_TG)}" if ADMIN_TG else "администратору"
DAY_MS = 86400 * 1000

ANNOUNCEMENT = (
    "Друзья, привет! 👋\n\n"
    "Хорошие новости: тестирование закончено, сервис доступа работает в полную силу — "
    "три сервера, стабильные подключения, бот с подписками и напоминаниями. "
    "А в декабре планирую добавить четвёртый сервер в Европе.\n\n"
    "За этим стоят реальные расходы: аренда серверов, их обслуживание и инструменты, "
    "на которых всё собрано и поддерживается. До сих пор я покрывал их сам, "
    "а теперь мы становимся <b>закрытым клубом</b> 🔑 Участники клуба платят членский взнос, "
    "и именно он держит всё это на плаву.\n\n"
    "<b>Как это устроено:</b>\n"
    "• Членский взнос — <b>3 000 ₽ в год</b> за одну учётную запись (≈ 250 ₽ в месяц).\n"
    "• Срок действия продлённой учётной записи — 1 год.\n"
    "• На одну учётную запись можно подключить до 5 устройств.\n"
    "• Доступ для домашнего роутера (у кого есть) — отдельная учётная запись по той же цене.\n"
    "• Взнос — это ваша доля расходов клуба на серверы, не больше. По итогам года покажу, "
    "сколько собрано и на что потрачено; если останется излишек — уменьшим взнос на следующий год.\n\n"
    "Заодно это отличная возможность <b>провести ревизию своих доступов</b> 🔍 "
    "Если у вас было 2–3 разных аккаунта для разных устройств — теперь хватит одного: "
    "на нём работают до 5 устройств. Нажмите кнопку ниже — бот покажет все ваши учётные записи.\n\n"
    "<b>Что важно знать:</b>\n"
    "• Текущие учётные записи работают до <b>31 октября</b>.\n"
    "• Если хотите остаться в клубе — внесите взнос до этой даты, и доступ продлится на год "
    "с сохранением всех настроек, переподключаться не нужно.\n"
    "• Оплатить можно в боте: «⏳ Продлить» → бот покажет сумму и номер для перевода по СБП.\n"
    "• Перед оплатой бот покажет короткие правила клуба. Главное: это закрытый клуб, "
    "а не коммерческий сервис, поэтому гарантий бесперебойной работы нет, а взнос не возвращается. "
    "Но я, как и раньше, делаю всё, чтобы всё работало.\n\n"
    f"Если есть вопросы — пишите {SUPPORT_CONTACT}. Рад, что вы в клубе! 🙌"
)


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


def _tg_of(client: dict) -> int:
    try:
        return int(client.get("tgId") or 0)
    except (TypeError, ValueError):
        return 0


async def _load_inbounds(config: Config) -> list:
    xui = _xui(config)
    try:
        await xui.login()
        return await xui.get_inbounds() or []
    finally:
        await xui.close()


def _announcement_kb():
    b = InlineKeyboardBuilder()
    b.button(text="🔍 Провести ревизию своих доступов", callback_data="club:audit")
    b.button(text="📋 Мои подписки", callback_data="user:subscriptions")
    if ADMIN_TG:
        b.button(text=f"✍️ Написать @{ADMIN_TG}", url=f"https://t.me/{ADMIN_TG}")
    b.adjust(1)
    return b.as_markup()


# ---------------------------------------------------------------- admin side

@router.message(Command("subscription_stats"), F.chat.type == "private")
async def cmd_subscription_stats(message: Message, config: Config):
    if not message.from_user or message.from_user.id not in config.ADMIN_IDS:
        return
    try:
        subscriptions = subscriptions_by_client(await load_inbounds(config))
    except (RuntimeError, ValueError):
        logger.warning("3x-ui subscription stats unavailable", exc_info=True)
        await message.answer("Не удалось получить список подписок из 3x-ui. Попробуйте позже.")
        return

    counts = [len(items) for items in subscriptions.values()]
    await message.answer(
        "📊 Сводка подписок\n\n"
        f"Клиентов с подписками: {len(counts)}\n"
        f"С одной подпиской: {counts.count(1)}\n"
        f"С двумя и более: {sum(count >= 2 for count in counts)}\n"
        f"Всего подписок: {sum(counts)}\n\n"
        "Учтены привязанные к Telegram подписки, включая истёкшие и отключённые."
    )


@router.message(Command("club_test"))
async def cmd_club_test(message: Message, config: Config, command: CommandObject):
    if message.from_user.id not in config.ADMIN_IDS:
        return
    arg = (command.args or "").strip()
    target = int(arg) if arg.isdigit() else message.chat.id
    try:
        await message.bot.send_message(target, ANNOUNCEMENT, reply_markup=_announcement_kb(), parse_mode="HTML")
    except Exception as e:
        await message.answer(f"Not sent to {target}: {e}")
        return
    if target != message.chat.id:
        await message.answer(f"Sent to {target}")


async def broadcast_preview(config: Config, *, back_to=None):
    inbounds = await load_inbounds(config)
    recipients = {_tg_of(c) for ib in inbounds for c in _parse_clients(ib)}
    recipients.discard(0)
    recipients -= set(config.ADMIN_IDS)
    b = InlineKeyboardBuilder()
    b.button(text=f"📨 Отправить ({len(recipients)})", callback_data="club:send_confirm")
    b.button(text="◀️ Назад" if back_to else "❌ Отмена", callback_data=back_to or "club:send_cancel")
    b.adjust(1)
    return (
        f"Рассылка объявления о клубе.\n\n"
        f"Получателей (уникальных Telegram ID, без админов): <b>{len(recipients)}</b>\n"
        f"Проверить вид сообщения: /club_test",
        b.as_markup(),
    )


@router.message(Command("club_send"))
async def cmd_club_send(message: Message, config: Config):
    if message.from_user.id not in config.ADMIN_IDS:
        return
    try:
        text, markup = await broadcast_preview(config)
    except RuntimeError:
        await message.answer("Список получателей сейчас недоступен.")
        return
    await message.answer(text, reply_markup=markup, parse_mode="HTML")


@router.callback_query(F.data == "club:send_cancel")
async def cb_club_cancel(callback: CallbackQuery, config: Config):
    if callback.from_user.id not in config.ADMIN_IDS:
        return await callback.answer()
    await callback.answer("Отменено")
    await callback.message.edit_text("Рассылка отменена.")


@router.callback_query(F.data == "club:send_confirm")
async def cb_club_confirm(callback: CallbackQuery, config: Config):
    if callback.from_user.id not in config.ADMIN_IDS:
        return await callback.answer()
    await callback.answer("Отправляю…")
    await callback.message.edit_text("⏳ Рассылка идёт…")

    inbounds = await _load_inbounds(config)
    recipients = sorted({_tg_of(c) for ib in inbounds for c in _parse_clients(ib)} - {0} - set(config.ADMIN_IDS))

    ok, failed = 0, []
    kb = _announcement_kb()
    for tg_id in recipients:
        for attempt in range(2):
            try:
                await callback.bot.send_message(tg_id, ANNOUNCEMENT, reply_markup=kb, parse_mode="HTML")
                ok += 1
                break
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
            except (TelegramForbiddenError, TelegramBadRequest) as e:
                failed.append((tg_id, type(e).__name__))
                break
            except Exception as e:  # сеть, прокси и пр.
                logger.warning("club broadcast to %s failed: %s", tg_id, e)
                failed.append((tg_id, "error"))
                break
        await asyncio.sleep(0.1)  # ~10 сообщений/с, с запасом к лимитам Telegram

    report = f"✅ Рассылка завершена.\n\nДоставлено: <b>{ok}</b> из {len(recipients)}"
    if failed:
        lines = "\n".join(f"• <code>{t}</code> — {r}" for t, r in failed)
        report += f"\n\nНе доставлено (бот заблокирован или не запущен):\n{lines}"
    logger.info("Club broadcast: %s ok, %s failed", ok, len(failed))
    b = InlineKeyboardBuilder()
    b.button(text="◀️ Назад", callback_data="ac:club")
    await callback.message.edit_text(report, reply_markup=b.as_markup(), parse_mode="HTML")


# ----------------------------------------------------------------- user side

@router.callback_query(F.data == "club:audit")
async def cb_club_audit(callback: CallbackQuery, config: Config):
    await callback.answer()
    user_id = callback.from_user.id
    inbounds = await _load_inbounds(config)
    now_ms = int(time.time() * 1000)

    found = []
    for ib in inbounds:
        for c in _parse_clients(ib):
            if _tg_of(c) == user_id:
                found.append((c, ib))

    b = InlineKeyboardBuilder()
    b.button(text="📋 Мои подписки", callback_data="user:subscriptions")
    if ADMIN_TG:
        b.button(text=f"✍️ Написать @{ADMIN_TG}", url=f"https://t.me/{ADMIN_TG}")
    b.button(text="🏠 Главное меню", callback_data="user:menu")
    b.adjust(1)

    if not found:
        await callback.message.answer(
            "🔍 <b>Ревизия доступов</b>\n\n"
            "За вашим Telegram-аккаунтом не найдено ни одной учётной записи.\n"
            f"Если пользуетесь доступом — напишите {SUPPORT_CONTACT}, привяжу учётную запись к вашему аккаунту.",
            reply_markup=b.as_markup(), parse_mode="HTML",
        )
        return

    lines = []
    for i, (c, ib) in enumerate(found, 1):
        email = escape(c.get("email", "—"))
        remark = escape(ib.get("remark", "") or f"#{ib.get('id')}")
        exp = c.get("expiryTime") or 0
        if not c.get("enable", True):
            state = "🔴 отключена"
        elif exp and exp < now_ms:
            state = "⚫ истекла"
        elif exp:
            state = f"🟢 до {time.strftime('%d.%m.%Y', time.localtime(exp / 1000))}"
        else:
            state = "🟢 бессрочно"
        limit = c.get("limitIp") or 0
        devices = f"до {limit} уст." if limit else "без лимита устройств"
        sub_id = c.get("subId", "")
        if sub_id and config.SUB_URL:
            link = f'<a href="{escape(config.SUB_URL + sub_id)}">ссылка подписки</a>'
        else:
            link = "ссылка — у администратора"
        lines.append(f"{i}. <b>{email}</b> · {remark}\n    {state} · {devices} · {link}")

    active = sum(1 for c, _ in found if c.get("enable", True))
    text = (
        "🔍 <b>Ревизия доступов</b>\n\n"
        f"За вашим Telegram-аккаунтом учётных записей: <b>{len(found)}</b> (активных: {active})\n\n"
        + "\n\n".join(lines)
    )
    if len(found) > 1:
        text += (
            "\n\n💡 Одна учётная запись теперь работает на <b>5 устройствах</b> — "
            "несколько личных обычно не нужны. Доступ для домашнего роутера остаётся отдельной записью.\n"
            f"Напишите {SUPPORT_CONTACT}, какую запись оставить, — лишние отключу."
        )
    await callback.message.answer(text, reply_markup=b.as_markup(), parse_mode="HTML",
                                  disable_web_page_preview=True)
