"""проверка сетевых сбоев с настоящим HTTP-сервером"""

import multiprocessing
import socket
import time
from collections.abc import Iterator
from multiprocessing.process import BaseProcess

import httpx
import pytest
import uvicorn

from src.application.checks import CheckFailed
from src.core.checker import Checker
from src.core.config import CheckerSettings

pytestmark = pytest.mark.integration


def serve(sock: socket.socket) -> None:
    config = uvicorn.Config("tests.unstable:app", log_level="critical")
    uvicorn.Server(config).run(sockets=[sock])


@pytest.fixture
def unstable_service() -> Iterator[tuple[str, BaseProcess]]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = sock.getsockname()
        process = multiprocessing.get_context("spawn").Process(
            target=serve, args=(sock,)
        )
        process.start()
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                with socket.create_connection(address, timeout=0.2):
                    break
            except OSError:
                if not process.is_alive() or time.monotonic() >= deadline:
                    pytest.fail("Не запустился тестовый сервер")
                time.sleep(0.02)
        yield f"http://127.0.0.1:{address[1]}", process
    finally:
        if process.is_alive():
            process.terminate()
        process.join(timeout=5)
        if process.is_alive():
            process.kill()
            process.join()


@pytest.mark.asyncio
async def test_http_failures(unstable_service: tuple[str, BaseProcess]) -> None:
    url, process = unstable_service
    settings = CheckerSettings(timeout=0.3, retries=0, failure_threshold=10)
    async with httpx.AsyncClient(base_url=url, trust_env=False) as client:
        checker = Checker(client, settings)
        assert (await checker.send(client.build_request("GET", "/"))).status_code == 200
        for query, cause in [
            ("status_code=500", httpx.HTTPStatusError),
            ("broken_content=true", httpx.RemoteProtocolError),
            ("broken_stream=true", httpx.RemoteProtocolError),
            ("bet_on_fail=1", httpx.HTTPStatusError),
            ("delay=1", TimeoutError),
        ]:
            with pytest.raises(CheckFailed) as error:
                await checker.send(client.build_request("GET", f"/?{query}"))
            assert isinstance(error.value.__cause__, cause), query
        settings.timeout = 3
        await checker.send(client.build_request("GET", "/?shutdown=true"))
        process.join(timeout=5)
        assert not process.is_alive()
        with pytest.raises(CheckFailed) as error:
            await checker.send(client.build_request("GET", "/"))
        assert isinstance(error.value.__cause__, httpx.ConnectError)
