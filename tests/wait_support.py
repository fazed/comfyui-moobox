"""Waiting for a condition in the async tests instead of sleeping a fixed time."""
import asyncio
import inspect
import os
import time

# A slower machine, such as a CI runner, sets MOOBOX_LOAD_SLACK to stretch the time limits of the load tests.
SLACK = float(os.environ.get("MOOBOX_LOAD_SLACK", "1"))


async def until(check, seconds=60.0):
    """Poll `check` (sync or async) until it returns something truthy and return that. The limit is generous on purpose: a busy machine
    only makes the wait longer, while a real hang still fails with the name of the check."""
    deadline = time.monotonic() + seconds
    while True:
        result = check()
        if inspect.isawaitable(result):
            result = await result
        if result:
            return result
        if time.monotonic() > deadline:
            raise AssertionError(f"still waiting after {seconds:.0f} s: {getattr(check, '__qualname__', check)}")
        await asyncio.sleep(0.02)
