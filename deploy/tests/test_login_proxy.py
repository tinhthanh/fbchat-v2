"""Trình duyệt đăng nhập ra Facebook qua cửa ra (omnichannel D45): relay, cờ Chromium, control."""

from __future__ import annotations

import base64
import importlib.util
import socket
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

_LOGIN = Path(__file__).resolve().parents[1] / "login"


def _load(name: str, file: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, _LOGIN / file)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


relay_mod: Any = _load("login_proxy_relay", "proxy_relay.py")
extract: Any = _load("login_extract_proxy", "extract_cookie.py")
control: Any = _load("login_control_proxy", "control.py")


class Upstream:
    """Proxy cửa ra giả: ghi đầu yêu cầu, trả 200 rồi dội lại byte nhận được."""

    def __init__(self) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.heads: list[str] = []
        threading.Thread(target=self._serve, daemon=True).start()

    @property
    def port(self) -> int:
        return int(self.sock.getsockname()[1])

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._echo, args=(conn,), daemon=True).start()

    def _echo(self, conn: socket.socket) -> None:
        with conn:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                data += chunk
            head, _, rest = data.partition(b"\r\n\r\n")
            self.heads.append(head.decode("latin-1"))
            conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n" + rest)
            while chunk := conn.recv(4096):
                conn.sendall(chunk)

    def close(self) -> None:
        self.sock.close()


@pytest.fixture
def upstream() -> Iterator[Upstream]:
    server = Upstream()
    yield server
    server.close()


def _ask(port: int, request: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(request)
        conn.shutdown(socket.SHUT_WR)
        data = b""
        while chunk := conn.recv(4096):
            data += chunk
        return data


def test_relay_adds_credentials_and_pipes_bytes(upstream: Upstream) -> None:
    relay = relay_mod.ProxyRelay(
        f"http://acc%40x:p%3Aw@127.0.0.1:{upstream.port}"
    ).start()
    try:
        reply = _ask(
            relay.port,
            b"CONNECT www.facebook.com:443 HTTP/1.1\r\n"
            b"Host: www.facebook.com:443\r\n"
            b"Proxy-Authorization: Basic Zm9yZ2Vk\r\n\r\nhello",
        )
    finally:
        relay.close()
    assert reply == b"HTTP/1.1 200 Connection established\r\n\r\nhello"
    head = upstream.heads[0].split("\r\n")
    assert head[0] == "CONNECT www.facebook.com:443 HTTP/1.1"
    expected = "Basic " + base64.b64encode(b"acc@x:p:w").decode()
    # Chỉ một Proxy-Authorization, của cửa ra (header của trình duyệt bị bỏ).
    assert [h for h in head if h.lower().startswith("proxy-authorization")] == [
        f"Proxy-Authorization: {expected}"
    ]


def test_relay_refuses_plain_http(upstream: Upstream) -> None:
    relay = relay_mod.ProxyRelay(f"http://127.0.0.1:{upstream.port}").start()
    try:
        reply = _ask(
            relay.port, b"GET http://www.facebook.com/ HTTP/1.1\r\nHost: x\r\n\r\n"
        )
    finally:
        relay.close()
    assert reply.startswith(b"HTTP/1.1 405")
    assert upstream.heads == []


def test_relay_never_connects_directly_when_egress_is_down() -> None:
    dead = socket.socket()
    dead.bind(("127.0.0.1", 0))
    port = dead.getsockname()[1]
    dead.close()
    relay = relay_mod.ProxyRelay(f"http://127.0.0.1:{port}").start()
    try:
        reply = _ask(relay.port, b"CONNECT www.facebook.com:443 HTTP/1.1\r\n\r\n")
    finally:
        relay.close()
    assert reply.startswith(b"HTTP/1.1 502")


@pytest.mark.parametrize("value", ["socks5://h:1", "h:1", "http://h", "http://h:1/p"])
def test_parse_proxy_rejects(value: str) -> None:
    with pytest.raises(ValueError):
        relay_mod.parse_proxy(value)


def test_chromium_uses_relay_and_blocks_side_channels() -> None:
    args = extract._chromium_args("http://127.0.0.1:4321")
    assert "--proxy-server=http://127.0.0.1:4321" in args
    assert "--force-webrtc-ip-handling-policy=disable_non_proxied_udp" in args
    assert "--disable-quic" in args
    assert args[-1].startswith("--app=")
    # Mật khẩu cửa ra không bao giờ nằm trên dòng lệnh của Chromium.
    assert not any("@" in a for a in args)


def test_chromium_without_proxy_is_unchanged() -> None:
    args = extract._chromium_args()
    assert not any(a.startswith("--proxy-server") for a in args)


def test_bad_fb_proxy_does_not_open_a_browser(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    opened: list[bool] = []
    monkeypatch.setattr(extract, "FB_PROXY", "socks5://fb-egress:1080")
    monkeypatch.setattr(extract, "_start_display", lambda: opened.append(True))
    monkeypatch.setattr(extract, "CONFIG_PATH", tmp_path / "config.json")
    assert extract.main() == 2
    assert opened == []


@pytest.fixture
def popen_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[dict[str, str]]:
    envs: list[dict[str, str]] = []

    class FakePopen:
        def __init__(self, *_: Any, env: dict[str, str], **__: Any) -> None:
            envs.append(env)
            self.stdout = None

        def poll(self) -> int | None:
            return None

    monkeypatch.setattr(control.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(control.threading.Thread, "start", lambda self: None)
    monkeypatch.setattr(control, "PROFILE_DIR", tmp_path / "profile")
    monkeypatch.setattr(control, "HANDOFF_DIR", None)
    monkeypatch.setattr(control, "_proc", None)
    monkeypatch.setenv("FB_PROXY", "http://clinic-default:8080")
    return envs


def test_control_start_passes_the_account_egress(
    popen_env: list[dict[str, str]],
) -> None:
    control.start("acc1", "facebook", "http://acc1:pw@fb-egress:8080")
    assert popen_env[0]["FB_PROXY"] == "http://acc1:pw@fb-egress:8080"


def test_control_start_empty_proxy_means_none(popen_env: list[dict[str, str]]) -> None:
    control.start("acc1", "facebook", "")
    assert popen_env[0]["FB_PROXY"] == ""


def test_control_start_defaults_to_container_proxy(
    popen_env: list[dict[str, str]],
) -> None:
    control.start("acc1")
    assert popen_env[0]["FB_PROXY"] == "http://clinic-default:8080"
