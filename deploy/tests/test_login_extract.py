from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "login_extract", Path(__file__).resolve().parents[1] / "login" / "extract_cookie.py"
)
assert _SPEC and _SPEC.loader
extract: Any = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(extract)


@pytest.fixture
def login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """main() không mở Chromium: trình duyệt "thấy" cookie trong browser["cookies"]."""
    browser: dict[str, Any] = {"cookies": {}}
    monkeypatch.setattr(extract, "CONFIG_PATH", tmp_path / "owner" / "config.json")
    monkeypatch.setattr(extract, "FORCE_LOGIN", True)
    monkeypatch.setattr(extract, "POLL_SECONDS", 0)
    monkeypatch.setattr(extract, "_start_display", lambda: None)
    monkeypatch.setattr(
        extract, "_read_facebook_cookies", lambda: dict(browser["cookies"])
    )
    return browser


def _saved() -> str:
    return json.loads(extract.CONFIG_PATH.read_text(encoding="utf-8"))["cookies"]


def test_relogin_with_another_account_keeps_the_old_cookie(
    login: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    extract.CONFIG_PATH.parent.mkdir()
    extract.CONFIG_PATH.write_text(
        json.dumps({"cookies": "c_user=1; xs=old;"}), encoding="utf-8"
    )
    login["cookies"] = {"c_user": "2", "xs": "new"}

    assert extract.main() == extract.WRONG_ACCOUNT_EXIT
    assert _saved() == "c_user=1; xs=old;"
    out = capsys.readouterr().out
    assert extract.WRONG_ACCOUNT_MARKER in out and "ID 1" in out and "ID 2" in out

    login["cookies"] = {"c_user": "1", "xs": "new"}
    assert extract.main() == 0
    assert _saved() == "c_user=1; xs=new;"


def test_browser_login_drops_the_bots_identity(login: dict[str, Any]) -> None:
    # Phiên từng nhận từ kênh Facebook (danh tính fb-bot), giờ đăng nhập lại bằng trình duyệt.
    extract.CONFIG_PATH.parent.mkdir()
    extract.CONFIG_PATH.write_text(
        json.dumps(
            {"cookies": "c_user=1; xs=old;", "user_agent": "UA", "sec_ch_ua": "CH"}
        ),
        encoding="utf-8",
    )
    login["cookies"] = {"c_user": "1", "xs": "new"}
    assert extract.main() == 0
    saved = json.loads(extract.CONFIG_PATH.read_text(encoding="utf-8"))
    assert "user_agent" not in saved and "sec_ch_ua" not in saved


def test_first_login_takes_any_account(login: dict[str, Any]) -> None:
    login["cookies"] = {"c_user": "7", "xs": "x"}
    assert extract.main() == 0
    assert _saved() == "c_user=7; xs=x;"


def test_chromium_loads_the_page_extension_when_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(extract, "PAGE_EXTENSION", tmp_path / "missing")
    args = extract._chromium_args()
    assert not any(a.startswith("--load-extension") for a in args)
    assert args[-1].startswith("--app=") and "--lang=vi-VN" in args

    ext = tmp_path / "ext"
    ext.mkdir()
    (ext / "manifest.json").write_text("{}")
    monkeypatch.setattr(extract, "PAGE_EXTENSION", ext)
    args = extract._chromium_args()
    assert f"--load-extension={ext}" in args
    assert f"--disable-extensions-except={ext}" in args
    assert "--disable-features=DisableLoadExtensionCommandLineSwitch" in args
    assert not any("remote-debugging" in a or "enable-automation" in a for a in args)
    assert args[-1].startswith("--app=")


def test_openbox_draws_no_window_decorations() -> None:
    # App vẽ khung trình duyệt bên ngoài: cửa sổ Chromium không viền, phóng to.
    assert "<decor>no</decor>" in extract.OPENBOX_CONFIG
    assert "<maximized>yes</maximized>" in extract.OPENBOX_CONFIG
