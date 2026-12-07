"""Проверка, что DI диспетчера доходит до хендлеров (имя `state` занято FSMContext aiogram)."""

import inspect

from bot import driver_handlers, handlers, steal_handlers


def test_handlers_do_not_use_reserved_state_name() -> None:
    for module in (handlers, driver_handlers, steal_handlers):
        for name, fn in vars(module).items():
            if inspect.iscoroutinefunction(fn):
                assert "state" not in inspect.signature(fn).parameters, name


def test_help_lists_every_menu_command() -> None:
    for cmd in handlers.COMMANDS:
        assert f"/{cmd.command}" in handlers.HELP
