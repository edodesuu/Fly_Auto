import asyncio
import time

import pytest

from bot.sentry import CaptchaRequiredError, SentryClient


def test_no_login_attempts_during_captcha_pause_and_token_resets_it() -> None:
    async def run() -> None:
        client = SentryClient("user", "pass", None)
        client._captcha_until = time.monotonic() + 600
        with pytest.raises(CaptchaRequiredError):
            await client.login()  # в сеть не идёт — пауза после captcha
        client.set_token("abc%3D")
        assert client._token == "abc=" and client._captcha_until == 0.0
        await client.close()

    asyncio.run(run())
