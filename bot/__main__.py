"""Точка входа: `python -m bot`."""

import asyncio
import logging
import os
from html import escape
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command

from bot.access import AllowListMiddleware
from bot.asm import AsmClient, read_asm_config
from bot.asm_grid import read_grid
from bot.config import Settings, load_settings
from bot.handlers import token
from bot.notifier import broadcast, watch_cancellations
from bot.reborn_handlers import COMMANDS as REBORN_COMMANDS, RebornSettings, router as reborn_router
from bot.reborn_history import PreviewHistory
from bot.reborn_planning import DispatchSnapshot, RebornPreview
from bot.dispatch import now_ny
from bot.scanner import Scanner
from bot.sentry import CaptchaRequiredError, SentryClient, SessionTakenError, UnauthorizedError
from bot.state import BotState

log = logging.getLogger("bot")


async def dispatch_loop(bot: Bot, settings: Settings, state: BotState, asm: AsmClient,
                        preview: RebornPreview, *, ui_read: bool = False) -> None:
    while True:
        started = asyncio.get_running_loop().time()
        try:
            day = now_ny().date()
            drivers = await asm.drivers()
            assignments = await asm.assignments(day, include_unassigned=True)
            shifts = await asm.shifts(day)
            grid = await read_grid(day) if ui_read else {}
            snapshot = DispatchSnapshot(day, shifts, assignments, drivers, grid)
            preview.dispatch = snapshot
            confirmed = preview.observe_assignments(snapshot)
            if confirmed:
                names = {driver.driver_id: driver.name for driver in drivers}
                messages = [
                    (f"ASM подтвердил назначение: {escape(', '.join(proposal.trips))} → "
                     f"{escape(names.get(proposal.driver_id, proposal.driver_id))}"
                     + (f"\n{escape(proposal.replace_trip)} остался у компании"
                        if proposal.replace_trip else ""), None)
                    for proposal in confirmed
                ]
                await broadcast(bot, set(settings.allowed_user_ids) - state.paused, lambda _chat: messages)
            await watch_cancellations(bot, set(settings.allowed_user_ids), state, asm)
        except Exception:
            preview.dispatch = None
            log.exception("Ошибка обновления назначений ASM")
        await asyncio.sleep(max(1, 150 - (asyncio.get_running_loop().time() - started)))


async def scan_loop(
    bot: Bot, settings: Settings, scanner: Scanner, state: BotState, asm: AsmClient | None,
    reborn_settings: RebornSettings,
    preview: RebornPreview,
) -> None:
    while True:
        started = asyncio.get_running_loop().time()
        try:
            result = await scanner.scan(include_groups=False)
            state.last_error = None
            state.captcha_notified = False
            log.info("Скан Sentry: на бирже %d, новых %d", result.total, len(result.fresh))
            await preview.scan(
                scanner, settings.sentry_provider_id, reborn_settings.snapshot(),
                big_still_enabled=lambda: reborn_settings.enabled("big"),
                asm=asm,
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
        except UnauthorizedError as e:
            state.last_error = str(e)
            log.warning("Sentry: %s", e)
            if reborn_settings.enabled("big") and not state.captcha_notified:
                state.captcha_notified = True
                await broadcast(bot, set(settings.allowed_user_ids), lambda _chat: [
                    ("Для /big подключи текущую сессию Firefox через /token или SENTRY_AUTH.", None),
                ])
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
        log.warning("ASM_DB_PASSWORD не задан: /big не сможет подтверждать взятие")
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    reborn_settings = RebornSettings(Path("data/reborn.sqlite3"))
    client.allow_login = lambda: not reborn_settings.enabled("big")
    dp = Dispatcher(scanner=scanner, bot_state=state, asm=asm, provider_id=settings.sentry_provider_id,
                    reborn_settings=reborn_settings,
                    driver_choices={}, sentry=client)
    access = AllowListMiddleware(settings.allowed_user_ids)
    dp.message.outer_middleware(access)
    dp.callback_query.outer_middleware(access)
    dp.message.register(token, Command("token"))
    dp.include_router(reborn_router)
    await bot.set_my_commands(REBORN_COMMANDS)
    preview = RebornPreview(
        PreviewHistory(reborn_settings.path.with_name("reborn_history.sqlite3")),
        live_big=asm is not None,
    )
    tasks = [asyncio.create_task(scan_loop(bot, settings, scanner, state, asm, reborn_settings, preview))]
    if asm is not None:
        tasks.append(asyncio.create_task(dispatch_loop(
            bot, settings, state, asm, preview, ui_read=os.getenv("REBORN_ASM_UI_READ") == "1",
        )))
    try:
        await dp.start_polling(bot)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await client.close()
        if asm is not None:
            asm.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
