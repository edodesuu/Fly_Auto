"""Точка входа: `python -m bot`."""

import asyncio
import logging
import os
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from bot.access import AllowListMiddleware
from bot.asm import AsmClient, read_asm_config
from bot.config import Settings, load_settings
from bot.notifier import broadcast, notify_market, replan_watches, watch_cancellations
from bot.reborn_handlers import COMMANDS as REBORN_COMMANDS, RebornSettings, router as reborn_router
from bot.reborn_history import PreviewHistory
from bot.reborn_planning import DispatchSnapshot, RebornPreview
from bot.dispatch import now_ny
from bot.scanner import Scanner
from bot.sentry import CaptchaRequiredError, SentryClient, SessionTakenError
from bot.state import BotState
from bot.steal_handlers import watch_steals
from bot.triplink import TriplinkClient, TriplinkError

log = logging.getLogger("bot")


async def dispatch_loop(bot: Bot, settings: Settings, state: BotState, asm: AsmClient,
                        preview: RebornPreview) -> None:
    while True:
        started = asyncio.get_running_loop().time()
        try:
            day = now_ny().date()
            drivers = await asm.drivers()
            assignments = await asm.assignments(day)
            shifts = await asm.shifts(day)
            preview.dispatch = DispatchSnapshot(day, shifts, assignments, drivers)
            await watch_cancellations(bot, set(settings.allowed_user_ids), state, asm)
        except Exception:
            preview.dispatch = None
            log.exception("Ошибка обновления назначений ASM")
        await asyncio.sleep(max(1, 150 - (asyncio.get_running_loop().time() - started)))


async def scan_loop(
    bot: Bot, settings: Settings, scanner: Scanner, state: BotState, asm: AsmClient | None,
    triplink: TriplinkClient | None,
    reborn_settings: RebornSettings,
    preview: RebornPreview,
) -> None:
    while True:
        started = asyncio.get_running_loop().time()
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
            await preview.scan(
                scanner, settings.sentry_provider_id, reborn_settings.snapshot(),
                big_still_enabled=lambda: reborn_settings.enabled("big"),
            )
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
        interval = min(50, max(20, settings.poll_seconds))
        await asyncio.sleep(max(1, interval - (asyncio.get_running_loop().time() - started)))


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
    reborn_settings = RebornSettings(Path("data/reborn.sqlite3"))
    dp = Dispatcher(scanner=scanner, bot_state=state, asm=asm, provider_id=settings.sentry_provider_id,
                    triplink=triplink, reborn_settings=reborn_settings,
                    driver_choices={})
    access = AllowListMiddleware(settings.allowed_user_ids)
    dp.message.outer_middleware(access)
    dp.callback_query.outer_middleware(access)
    dp.include_router(reborn_router)
    await bot.set_my_commands(REBORN_COMMANDS)
    preview = RebornPreview(
        PreviewHistory(reborn_settings.path.with_name("reborn_history.sqlite3")),
        live_big=os.getenv("REBORN_BIG_LIVE") == "1",
    )
    tasks = [asyncio.create_task(scan_loop(bot, settings, scanner, state, asm, triplink, reborn_settings, preview))]
    if asm is not None:
        tasks.append(asyncio.create_task(dispatch_loop(bot, settings, state, asm, preview)))
    try:
        await dp.start_polling(bot)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await client.close()
        if triplink is not None:
            await triplink.close()
        if asm is not None:
            asm.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
