"""Proxy của bridge E2EE: kiểm tra giá trị và chuyển vào cấu hình ``newClient``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from _messaging import _listening_e2ee as e2ee
from _messaging import _send_e2ee as e2ee_sender


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, None),
        ("", None),
        ("   ", None),
        ("http://fb-egress:8080", "http://fb-egress:8080"),
        (" http://acc:pw@fb-egress:8080/ ", "http://acc:pw@fb-egress:8080/"),
        ("https://proxy.example:443", "https://proxy.example:443"),
    ],
)
def test_validate_proxy_accepts_http_connect(
    value: str | None, expected: str | None
) -> None:
    assert e2ee._validate_proxy(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "socks5://fb-egress:1080",
        "fb-egress:8080",
        "http://fb-egress",
        "http://fb-egress:8080/path",
        "http://fb-egress:8080?x=1",
        "http://fb-egress:notaport",
    ],
)
def test_validate_proxy_rejects_unusable_values(value: str) -> None:
    with pytest.raises(ValueError):
        e2ee._validate_proxy(value)


def test_validate_proxy_error_hides_password() -> None:
    with pytest.raises(ValueError) as info:
        e2ee._validate_proxy("ftp://acc:topsecret@fb-egress:8080")
    assert "topsecret" not in str(info.value)


def test_validate_proxy_rejects_non_string() -> None:
    with pytest.raises(TypeError):
        e2ee._validate_proxy(8080)  # type: ignore[arg-type]


def test_listener_rejects_bad_proxy_before_any_io(mock_dataFB: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        e2ee.listeningE2EEEvent(mock_dataFB, proxy="socks5://fb-egress:1080")


class _StopAfterConfig(Exception):
    pass


def _capture_listener_cfg(
    monkeypatch: pytest.MonkeyPatch, listener: e2ee.listeningE2EEEvent
) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    class FakeBridge:
        def __init__(self, binary: Path, **_: Any) -> None:
            self.binary = binary

        def connect_client(self, cfg: dict[str, Any], **_: Any) -> None:
            captured.update(cfg)
            raise _StopAfterConfig

        def close(self, *_: Any, **__: Any) -> None:
            pass

    monkeypatch.setattr(e2ee, "_BridgeProcess", FakeBridge)
    with pytest.raises(Exception) as info:
        listener.connect_mqtt_blocking()
    chain: BaseException | None = info.value
    while chain is not None and not isinstance(chain, _StopAfterConfig):
        chain = chain.__cause__ or chain.__context__
    assert chain is not None, f"unexpected failure: {info.value!r}"
    return captured


def test_listener_passes_proxy_to_bridge(
    monkeypatch: pytest.MonkeyPatch, mock_dataFB: dict[str, Any]
) -> None:
    listener = e2ee.listeningE2EEEvent(
        mock_dataFB, binary_path="fake-bridge", proxy="http://acc:pw@fb-egress:8080"
    )
    cfg = _capture_listener_cfg(monkeypatch, listener)
    assert cfg["proxy"] == "http://acc:pw@fb-egress:8080"


def test_listener_proxy_set_after_constructor_is_used(
    monkeypatch: pytest.MonkeyPatch, mock_dataFB: dict[str, Any]
) -> None:
    listener = e2ee.listeningE2EEEvent(mock_dataFB, binary_path="fake-bridge")
    listener.proxy = "http://fb-egress:8080"
    cfg = _capture_listener_cfg(monkeypatch, listener)
    assert cfg["proxy"] == "http://fb-egress:8080"


def test_listener_without_proxy_sends_no_proxy_key(
    monkeypatch: pytest.MonkeyPatch, mock_dataFB: dict[str, Any]
) -> None:
    listener = e2ee.listeningE2EEEvent(mock_dataFB, binary_path="fake-bridge")
    cfg = _capture_listener_cfg(monkeypatch, listener)
    assert "proxy" not in cfg


def test_standalone_sender_passes_proxy(
    monkeypatch: pytest.MonkeyPatch, mock_dataFB: dict[str, Any]
) -> None:
    configs: list[dict[str, Any]] = []

    class FakeBridge:
        def __init__(self, binary: Path) -> None:
            self.binary = binary

        def call_blocking(
            self,
            method: str,
            params: dict[str, Any] | None = None,
            timeout: float = 60.0,
        ) -> dict[str, Any]:
            if method == "newClient":
                configs.append(dict(params or {}))
            if method == "connect":
                return {"user": {"id": "10001234567890"}}
            return {}

        def close(self) -> None:
            pass

    monkeypatch.setattr(e2ee_sender, "_BridgeProcess", FakeBridge)
    sender = e2ee_sender.api(
        dataFB=mock_dataFB, binary_path="fake-bridge", proxy="http://fb-egress:8080"
    )
    sender.connect()
    assert configs[0]["proxy"] == "http://fb-egress:8080"


def test_reused_sender_rejects_proxy(mock_dataFB: dict[str, Any]) -> None:
    listener = e2ee.listeningE2EEEvent(mock_dataFB)
    with pytest.raises(ValueError):
        e2ee_sender.api(listener=listener, proxy="http://fb-egress:8080")
