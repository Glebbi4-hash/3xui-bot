import asyncio
import logging
import os

import mini_app
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.client.session.aiohttp import AiohttpSession
from config import Config
from handlers import admin_clients, start, clients, connection, server_stats, requests, monitoring, club, payments
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from tasks import check_expiring

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

async def main():
    config = Config()
    proxy = os.getenv("HTTPS_PROXY")
    session = AiohttpSession(proxy=proxy) if proxy else None
    bot = Bot(token=config.BOT_TOKEN, session=session) if session else Bot(token=config.BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(admin_clients.router)
    dp.include_router(club.router)
    dp.include_router(payments.router)
    dp.include_router(requests.router)
    dp.include_router(monitoring.router)
    dp.include_router(start.router)
    dp.include_router(clients.router)
    dp.include_router(connection.router)
    dp.include_router(server_stats.router)
    scheduler = AsyncIOScheduler(timezone="Europe/Moscow")
    scheduler.add_job(check_expiring, "cron", hour=18, minute=0, args=[bot, config])
    scheduler.start()
    logger.info("Scheduler started (expiry check daily 18:00 MSK)")
    logger.info("Bot started")
    runner = None
    try:
        runner = await mini_app.start(config, bot)
    except OSError:
        logger.exception("Mini App listener unavailable")
    try:
        await dp.start_polling(
            bot, config=config, mini_app_url=mini_app.PUBLIC_URL if runner else None,
        )
    finally:
        if runner:
            await runner.cleanup()

if __name__ == "__main__":
    asyncio.run(main())
