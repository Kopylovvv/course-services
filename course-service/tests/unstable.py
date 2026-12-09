"""Тестовый сервис из задания № 6. Запускается в отдельном процессе."""

import asyncio
import os
import random
import signal
import sys
import time
from collections.abc import AsyncIterator

from fastapi import FastAPI, Query, Response
from fastapi.responses import StreamingResponse

app = FastAPI()


async def not_stable_stream(delay: int) -> AsyncIterator[bytes]:
    yield b"1" * 1_000
    yield b"2" * 1_000
    await asyncio.sleep(delay)
    raise ConnectionResetError


@app.get("/")
async def unstable(
    status_code: int = Query(default=200),
    delay: int = Query(default=0),
    bet_on_fail: float = Query(default=0),
    broken_content: bool = Query(default=False),
    broken_stream: bool = Query(default=False),
    shutdown: bool = Query(default=False),
) -> Response:
    if delay:
        time.sleep(delay)
    if bet_on_fail and random.random() < bet_on_fail:
        sys.exit()
    if broken_content:
        return Response(status_code=status_code, headers={"Content-Length": "1"})
    if broken_stream:
        return StreamingResponse(not_stable_stream(delay))
    if shutdown:
        await asyncio.sleep(delay)
        os.kill(os.getpid(), signal.SIGTERM)
    return Response(status_code=status_code)
