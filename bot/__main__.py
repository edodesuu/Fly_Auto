"""Точка входа: `python -m bot`."""

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from bot.access import AllowListMiddleware
from bot.asm import AsmClient, read_asm_config
from bot.driver_handlers import router as driver_router
from bot.config import Settings, load_settings
from bot.handlers import COMMANDS, router
from bot.notifier import broadcast, notify_market, replan_watches, watch_cancellations
from bot.scanner import Scanner
from bot.sentry import CaptchaRequiredError, SentryClient, SessionTakenError
from bot.state import BotState
from bot.steal_handlers import router as steal_router, watch_steals
from bot.triplink import TriplinkClient, TriplinkError

log = logging.getLogger("bot")


async def scan_loop(
    bot: Bot, settings: Settings, scanner: Scanner, state: BotState, asm: AsmClient | None,
    triplink: TriplinkClient | None,
) -> None:
    while True:
        try:
            await watch_steals(bot, state, triplink)
        except TriplinkError as e:
            log.warning("triplink: %s", e)
        except Exception:  # noqa: BLE001 — сбой triplink не должен останавливать скан sentry
            log.exception("Ошибка /steal")
        try:
            result = await scanner.scan()
            state.last_error = None
            state.captcha_notified = False
            log.info("Скан: на бирже %d, новых %d, триплов/мульти %d",
                     result.total, len(result.fresh), len(result.new_groups))
            await notify_market(bot, set(settings.allowed_user_ids), state, result)
            await replan_watches(bot, scanner, state, asm, settings.sentry_provider_id)
            await watch_cancellations(bot, set(settings.allowed_user_ids), state, asm)
        except CaptchaRequiredError as e:
            state.last_error = str(e)
            log.warning("Sentry: %s", e)
            if not state.captcha_notified:
                state.captcha_notified = True
                alert = [(f"⚠️ {e}", None)]
                await broadcast(bot, set(settings.allowed_user_ids), lambda _chat: alert)
        except SessionTakenError as e:
            state.last_error = str(e)
            log.warning("Sentry: %s", e)
        except Exception as e:  # noqa: BLE001 — цикл не должен падать от сбоя сети/sentry
            state.last_error = str(e)
            log.exception("Ошибка скана")
        await asyncio.sleep(settings.poll_seconds)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    if not settings.allowed_user_ids:
        log.warning("ALLOWED_USER_IDS пуст: бот никого не пустит и никому не пришлёт уведомления")
    client = SentryClient(settings.sentry_login, settings.sentry_password, settings.sentry_auth)
    scanner = Scanner(client)
    state = BotState()
    asm = AsmClient(read_asm_config(), settings.asm_db_password) if settings.asm_db_password else None
    if asm is None:
        log.warning("ASM_DB_PASSWORD не задан: /driver отключён")
    triplink = None
    if settings.triplink_token or (settings.triplink_login and settings.triplink_password):
        triplink = TriplinkClient(settings.triplink_login, settings.triplink_password, settings.triplink_token)
    else:
        log.warning("TRIPAI_LOGIN/TRIPAI_PASSWD не заданы: /steal отключён")
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(scanner=scanner, bot_state=state, asm=asm, provider_id=settings.sentry_provider_id,
                    triplink=triplink)
    dp.message.outer_middleware(AllowListMiddleware(settings.allowed_user_ids))
    dp.include_router(router)
    dp.include_router(driver_router)
    dp.include_router(steal_router)
    await bot.set_my_commands(COMMANDS)
    loop_task = asyncio.create_task(scan_loop(bot, settings, scanner, state, asm, triplink))
    try:
        await dp.start_polling(bot)
    finally:
        loop_task.cancel()
        await client.close()
        if triplink is not None:
            await triplink.close()
        if asm is not None:
            asm.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
