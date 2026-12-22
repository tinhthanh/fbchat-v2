"""FB_PROXY: fb-bot ra Facebook qua cửa ra, gateway đi thẳng, proxy hỏng không nối thẳng."""

from __future__ import annotations

import os
import socket
import threading
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

import fb_proxy
import multi_main

_ENV_NAMES = (
    "FB_PROXY",
    "HTTPS_PROXY",
    "https_proxy",
    "HTTP_PROXY",
    "http_proxy",
    "ALL_PROXY",
    "all_proxy",
    "NO_PROXY",
    "no_proxy",
    "GATEWAY_URL",
)


@pytest.fixture(autouse=True)
def _clean_proxy_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in _ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    yield
    # configure_proxy ghi thẳng os.environ: monkeypatch chỉ khôi phục biến nó đã đụng.
    for name in _ENV_NAMES:
        os.environ.pop(name, None)
    multi_main._fb_proxy = None


class ConnectRecorder:
    """Proxy CONNECT ghi lại đích và từ chối mọi tunnel (test không ra mạng)."""

    def __init__(self) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.requests: list[tuple[str, str]] = []
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    @property
    def port(self) -> int:
        return int(self.sock.getsockname()[1])

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                head = data.decode("latin-1").split("\r\n")
                auth = next(
                    (
                        line.split(":", 1)[1].strip()
                        for line in head[1:]
                        if line.lower().startswith("proxy-authorization:")
                    ),
                    "",
                )
                self.requests.append((head[0], auth))
                conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")

    def close(self) -> None:
        self.sock.close()


@pytest.fixture
def recorder() -> Iterator[ConnectRecorder]:
    proxy = ConnectRecorder()
    yield proxy
    proxy.close()


def test_without_fb_proxy_nothing_changes() -> None:
    assert fb_proxy.configure_proxy() is None
    assert "HTTPS_PROXY" not in os.environ
    assert "NO_PROXY" not in os.environ


@pytest.mark.parametrize(
    "value", ["socks5://fb-egress:1080", "fb-egress:8080", "http://fb-egress"]
)
def test_unusable_fb_proxy_stops_the_bot(value: str) -> None:
    with pytest.raises(ValueError):
        fb_proxy.configure_proxy(value)
    assert "HTTPS_PROXY" not in os.environ


def test_sets_proxy_env_and_bypasses_only_gateway_and_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FB_PROXY", "http://acc:pw@fb-egress:8080")
    monkeypatch.setenv("GATEWAY_URL", "http://omi-x-gateway:8080")
    monkeypatch.setenv("ALL_PROXY", "socks5://elsewhere:1080")
    assert fb_proxy.configure_proxy() == "http://acc:pw@fb-egress:8080"
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        assert os.environ[name] == "http://acc:pw@fb-egress:8080"
    assert "ALL_PROXY" not in os.environ
    assert os.environ["NO_PROXY"].split(",") == [
        "localhost",
        "127.0.0.1",
        "::1",
        "omi-x-gateway",
    ]
    assert os.environ["no_proxy"] == os.environ["NO_PROXY"]


def test_proxy_host_hides_credentials() -> None:
    assert fb_proxy.proxy_host("http://acc:pw@fb-egress:8080") == "fb-egress:8080"
    assert fb_proxy.proxy_host("http://[::1]:3128") == "[::1]:3128"


@pytest.mark.asyncio
async def test_httpx_reaches_facebook_only_through_proxy(
    recorder: ConnectRecorder,
) -> None:
    fb_proxy.configure_proxy(
        f"http://acc:pw@127.0.0.1:{recorder.port}",
        gateway_url="http://omi-x-gateway:8080",
    )
    async with httpx.AsyncClient(timeout=5) as client:
        with pytest.raises(httpx.ProxyError):
            await client.get("https://www.facebook.com/robots.txt")
        gateway = client._transport_for_url(httpx.URL("http://omi-x-gateway:8080/v1"))
        facebook = client._transport_for_url(httpx.URL("https://www.facebook.com/"))
    assert recorder.requests[0][0] == "CONNECT www.facebook.com:443 HTTP/1.1"
    assert recorder.requests[0][1].startswith("Basic ")
    assert gateway is client._transport  # gateway không qua proxy
    assert facebook is not client._transport


@pytest.mark.asyncio
async def test_dead_egress_counts_as_offline(recorder: ConnectRecorder) -> None:
    """Cửa ra từ chối: coi như mất mạng (thử lại mãi), không bỏ tài khoản sau 5 lần."""
    fb_proxy.configure_proxy(f"http://127.0.0.1:{recorder.port}")
    async with httpx.AsyncClient(timeout=5) as client:
        assert await multi_main.facebook_reachable(client) is False
        assert await multi_main._is_offline_error(RuntimeError("bridge"), client)


def test_account_bot_hands_proxy_to_listener(mock_dataFB: dict[str, Any]) -> None:
    multi_main._fb_proxy = "http://fb-egress:8080"
    bot = multi_main.AccountBot(mock_dataFB, account="acc1", device_path="/d.json")
    assert bot.listener.proxy == "http://fb-egress:8080"


def test_account_bot_without_proxy(mock_dataFB: dict[str, Any]) -> None:
    bot = multi_main.AccountBot(mock_dataFB, account="acc1", device_path="/d.json")
    assert bot.listener.proxy is None
