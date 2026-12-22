"""Relay CONNECT trên loopback cho Chromium đăng nhập (omnichannel docs/plan-fb-egress.md, D45).

Chromium không nhận tên và mật khẩu proxy trên dòng lệnh (``--proxy-server`` bỏ
phần ``user:pass@``, rồi hỏi bằng hộp thoại). Relay này nghe ``127.0.0.1:<cổng
ngẫu nhiên>``, nhận ``CONNECT host:port`` của Chromium, gửi tiếp lên proxy của cửa
ra kèm ``Proxy-Authorization``, rồi chuyển byte hai chiều. Mật khẩu không nằm trên
dòng lệnh của Chromium (``ps`` thấy được) và trang web không thấy gì khác.

Chỉ nhận CONNECT (Facebook là HTTPS); yêu cầu khác trả 405. Cửa ra không nối được
thì trả 502 cho Chromium: không bao giờ nối thẳng.
"""

from __future__ import annotations

import base64
import re
import socket
import ssl
import threading
from urllib.parse import unquote, urlsplit

MAX_HEAD = 16384
CONNECT_TIMEOUT = 15.0
_TARGET = re.compile(r"^[A-Za-z0-9.-]{1,253}:[0-9]{1,5}$")


def parse_proxy(raw: str | None) -> str | None:
    """Kiểm ``FB_PROXY`` (``http(s)://[user:pass@]host:port``); trống trả None.

    Cùng luật với ``_validate_proxy`` của thư viện (image đăng nhập không có
    thư viện). Lỗi không chứa mật khẩu.
    """
    value = (raw or "").strip()
    if not value:
        return None
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise ValueError("proxy URL không hợp lệ") from None
    if parts.scheme not in {"http", "https"}:
        raise ValueError("proxy phải là http:// hoặc https:// (HTTP CONNECT)")
    if not parts.hostname or port is None:
        raise ValueError("proxy cần host và cổng")
    if parts.path not in {"", "/"} or parts.query or parts.fragment:
        raise ValueError("proxy không được có path hay query")
    return value


class ProxyRelay:
    def __init__(self, upstream: str) -> None:
        proxy = parse_proxy(upstream)
        if proxy is None:
            raise ValueError("thiếu proxy")
        parts = urlsplit(proxy)
        self._host = parts.hostname or ""
        self._port = int(parts.port or 0)
        self._tls = parts.scheme == "https"
        self._auth = ""
        if parts.username is not None:
            raw = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
            self._auth = "Basic " + base64.b64encode(raw.encode()).decode()
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(64)

    @property
    def port(self) -> int:
        return int(self._server.getsockname()[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> ProxyRelay:
        threading.Thread(target=self._accept, daemon=True).start()
        return self

    def close(self) -> None:
        self._server.close()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self._server.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            conn.settimeout(CONNECT_TIMEOUT)
            head, rest = _read_head(conn)
            if head is None:
                return
            request_line = head.split(b"\r\n", 1)[0].decode("latin-1")
            method, _, remainder = request_line.partition(" ")
            target = remainder.partition(" ")[0]
            if method != "CONNECT":
                conn.sendall(
                    b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\n\r\n"
                )
                return
            if not _TARGET.match(target):
                conn.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
                return
            try:
                upstream = self._open_upstream()
            except OSError:
                conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                return
            lines = [f"CONNECT {target} HTTP/1.1", f"Host: {target}"]
            if self._auth:
                lines.append(f"Proxy-Authorization: {self._auth}")
            upstream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + rest)
            conn.settimeout(None)
            upstream.settimeout(None)
            _pipe(conn, upstream)
        except OSError:
            pass
        finally:
            for sock in (conn, upstream):
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass

    def _open_upstream(self) -> socket.socket:
        sock = socket.create_connection(
            (self._host, self._port), timeout=CONNECT_TIMEOUT
        )
        if self._tls:
            context = ssl.create_default_context()
            sock = context.wrap_socket(sock, server_hostname=self._host)
        return sock


def _read_head(conn: socket.socket) -> tuple[bytes | None, bytes]:
    data = b""
    while b"\r\n\r\n" not in data:
        if len(data) > MAX_HEAD:
            return None, b""
        chunk = conn.recv(4096)
        if not chunk:
            return None, b""
        data += chunk
    head, _, rest = data.partition(b"\r\n\r\n")
    return head, rest


def _pipe(a: socket.socket, b: socket.socket) -> None:
    """Chuyển byte hai chiều tới khi một bên đóng."""

    def copy(src: socket.socket, dst: socket.socket) -> None:
        try:
            while True:
                chunk = src.recv(65536)
                if not chunk:
                    break
                dst.sendall(chunk)
        except OSError:
            pass
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    other = threading.Thread(target=copy, args=(b, a), daemon=True)
    other.start()
    copy(a, b)
    other.join()
