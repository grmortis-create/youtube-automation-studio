"""Python 3.10 shims for the vendored engine (it was written for 3.12).

``asyncio.timeout`` arrived in 3.11. This context manager behaves like it for
the engine's uses: on expiry the current task is cancelled and the built-in
``TimeoutError`` is raised (not ``asyncio.TimeoutError``, which is a different
class on 3.10 — jev_service catches the built-in one).
"""
from __future__ import annotations

import asyncio
import contextlib


@contextlib.asynccontextmanager
async def timeout(delay: float | None):
    if delay is None:
        yield
        return
    task = asyncio.current_task()
    fired: list[int] = []

    def _expire() -> None:
        fired.append(1)
        if task is not None:
            task.cancel()

    handle = asyncio.get_running_loop().call_later(delay, _expire)
    try:
        yield
    except asyncio.CancelledError:
        if fired:
            raise TimeoutError from None
        raise
    finally:
        handle.cancel()
