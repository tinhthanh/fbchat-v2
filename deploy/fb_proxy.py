"""Cửa ra mạng của fb-bot (omnichannel docs/plan-fb-egress.md, D45).

``FB_PROXY`` (``http://[user:pass@]host:port``, proxy HTTP CONNECT): mọi kết nối
tới Facebook của tiến trình đi qua proxy này, để Facebook thấy IP của cửa ra (máy
lễ tân của phòng khám) thay vì IP máy chủ. Một tiến trình một proxy: omi chạy mỗi
tài khoản một container (``BOT_ACCOUNT``).

- Python: đặt ``HTTPS_PROXY``/``HTTP_PROXY`` của tiến trình, nên mọi
  ``httpx.AsyncClient`` (cả client thư viện tự tạo như ``dataGetHome``, session
  keeper) đi qua proxy. ``NO_PROXY`` chỉ gồm gateway và loopback.
- Bridge: listener truyền ``proxy`` vào ``newClient`` (HTTP, socket, E2EE, media).

Proxy hỏng hay cửa ra mất kết nối thì lỗi, không bao giờ tự nối thẳng: bot coi như
mất mạng và thử lại mãi (``facebook_reachable`` cũng đi qua proxy).
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from _messaging._listening_e2ee import _validate_proxy

PROXY_ENV = "FB_PROXY"
_PROXY_VARS = ("HTTPS_PROXY", "HTTP_PROXY")
_LOOPBACK = ("localhost", "127.0.0.1", "::1")


def proxy_host(proxy: str) -> str:
    """host:port của proxy để ghi log (không có tên và mật khẩu)."""
    parts = urlsplit(proxy)
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    return f"{host}:{parts.port}" if parts.port else host


def configure_proxy(
    raw: str | None = None, gateway_url: str | None = None
) -> str | None:
    """Đọc ``FB_PROXY`` (hoặc ``raw``), đặt biến proxy của tiến trình và trả URL đã kiểm.

    Gọi trước khi tạo client HTTP nào (httpx đọc biến môi trường lúc tạo client).
    Trống: không đụng gì, giữ hành vi cũ. Sai: ``ValueError`` (dừng bot thay vì
    chạy bằng IP máy chủ).
    """
    value = os.environ.get(PROXY_ENV, "") if raw is None else raw
    proxy = _validate_proxy(value)
    if proxy is None:
        return None
    for name in _PROXY_VARS:
        # urllib (httpx dùng) ưu tiên tên viết thường khi có cả hai.
        os.environ[name] = proxy
        os.environ[name.lower()] = proxy
    # ALL_PROXY có thể trỏ nơi khác cho giao thức lạ: bỏ để không có đường ra thứ hai.
    os.environ.pop("ALL_PROXY", None)
    os.environ.pop("all_proxy", None)
    gateway = (
        gateway_url if gateway_url is not None else os.environ.get("GATEWAY_URL", "")
    )
    bypass = list(_LOOPBACK)
    gateway_host = urlsplit(gateway).hostname if gateway else None
    if gateway_host and gateway_host not in bypass:
        bypass.append(gateway_host)
    os.environ["NO_PROXY"] = ",".join(bypass)
    os.environ["no_proxy"] = os.environ["NO_PROXY"]
    return proxy
