from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "login_control", Path(__file__).resolve().parents[1] / "login" / "control.py"
)
assert _SPEC and _SPEC.loader
control: Any = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(control)


@pytest.fixture
def fake_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """extract_cookie.py giả: thoát 0 khi có file "done", chạy tiếp nếu chưa."""
    script = tmp_path / "fake_extract.py"
    done = tmp_path / "done"
    script.write_text(
        "import os, pathlib, sys, time\n"
        f"done = pathlib.Path({str(done)!r})\n"
        "assert os.environ['FORCE_LOGIN'] == '1'\n"
        f"pathlib.Path({str(tmp_path / 'config_path')!r}).write_text("
        "os.environ.get('CONFIG_PATH', ''))\n"
        "while not done.exists():\n"
        "    time.sleep(0.05)\n"
        "print('[login] Đã phát hiện đăng nhập, đóng Chromium...', flush=True)\n"
        "time.sleep(0.3)\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    profile = tmp_path / "profile"
    profile.mkdir()
    monkeypatch.setattr(control, "SCRIPT", script)
    monkeypatch.setattr(control, "PROFILE_DIR", profile)
    monkeypatch.setattr(control, "_proc", None)
    monkeypatch.setattr(
        control,
        "_state",
        {
            "account": "",
            "target": "facebook",
            "status": "idle",
            "message": "",
            "at": 0.0,
        },
    )
    monkeypatch.setattr(control.sys, "executable", sys.executable)
    return done


def _wait(pred: Any, timeout: float = 5.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return
        time.sleep(0.05)
    raise AssertionError("timeout")


def test_session_lifecycle(fake_login: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vnc = {"up": False}
    monkeypatch.setattr(control, "_vnc_ready", lambda: vnc["up"])

    status, state = control.start("shop1")
    assert status == 202 and state["status"] == "starting"
    assert not control.PROFILE_DIR.exists()  # hồ sơ cũ bị xoá trước phiên

    assert control.start("other")[0] == 409
    assert control.start("shop1")[0] == 200  # cùng tài khoản: trả phiên đang chạy

    vnc["up"] = True
    assert control.snapshot()["status"] == "running"

    fake_login.write_text("1")
    _wait(lambda: control.snapshot()["status"] == "saving")
    _wait(lambda: control.snapshot()["status"] == "success")
    assert control.snapshot()["account"] == "shop1"


QR_PNG = "data:image/png;base64," + "A" * 5000


def test_page_state_reaches_the_session_only_while_running(
    fake_login: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(control, "_page", {})
    monkeypatch.setattr(control, "_vnc_ready", lambda: True)
    assert not control.set_page(
        {"kind": "qr", "qr": QR_PNG, "code": "QSA-ASG-DGIE"}
    )  # chưa có phiên

    control.start("shop1")
    assert "page" not in control.snapshot()
    assert control.set_page({"kind": "qr", "qr": QR_PNG, "code": "QSA-ASG-DGIE"})
    assert control.snapshot()["page"] == {
        "kind": "qr",
        "qr": QR_PNG,
        "code": "QSA-ASG-DGIE",
    }

    # QR chưa vẽ xong, mã lạ, ảnh không phải PNG: chỉ là trang đăng nhập.
    for bad in (
        {"kind": "qr", "qr": "data:image/png;base64,AAAA", "code": "QSA-ASG-DGIE"},
        {"kind": "qr", "qr": QR_PNG, "code": "<b>x</b>"},
        {
            "kind": "qr",
            "qr": "javascript:alert(1)" + "A" * 5000,
            "code": "QSA-ASG-DGIE",
        },
    ):
        assert control.set_page(bad)
        assert control.snapshot()["page"] == {"kind": "login"}
    assert control.set_page({"kind": "verify", "path": "/checkpoint/1"})
    assert control.snapshot()["page"] == {"kind": "verify"}
    assert not control.set_page({"kind": "evil"})

    # Trang thôi báo (Chromium treo, đang đóng): không còn coi là đang hiện.
    control._page["at"] -= control.PAGE_FRESH_SECONDS + 1
    assert "page" not in control.snapshot()

    control.set_page({"kind": "verify"})
    control.stop()
    assert "page" not in control.snapshot() and control._page == {}


def test_nav_and_commands_for_the_cloud_browser(
    fake_login: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(control, "_page", {})
    monkeypatch.setattr(control, "_nav", {})
    monkeypatch.setattr(control, "_commands", [])
    monkeypatch.setattr(control, "_vnc_ready", lambda: True)
    assert control.queue_command("shop1", "reload")[0] == 409  # chưa có phiên
    assert not control.set_nav({"host": "www.facebook.com", "path": "/login"})

    control.start("shop1")
    nav = {
        "host": "www.facebook.com",
        "path": "/checkpoint/1?token=secret#x",
        "secure": True,
        "title": "Kiểm tra bảo mật",
        "loading": False,
        "zoom": 1.25,
    }
    assert control.set_nav(nav)
    assert control.snapshot()["nav"] == {
        "host": "www.facebook.com",
        "path": "/checkpoint/1",  # không query, không fragment
        "secure": True,
        "title": "Kiểm tra bảo mật",
        "loading": False,
        "zoom": 1.25,
    }
    assert not control.set_nav({"host": "evil host/../"})

    # Lệnh của app: chỉ cho đúng tài khoản đang đăng nhập, lệnh biết trước, tối đa 5 lệnh chờ.
    assert control.queue_command("other", "reload")[0] == 409
    assert control.queue_command("shop1", "rm -rf")[0] == 400
    assert control.queue_command("shop1", "reload")[0] == 202
    assert control.queue_command("shop1", "zoom_in")[0] == 202
    assert control.take_commands() == ["reload", "zoom_in"]
    assert control.take_commands() == []
    for _ in range(control.MAX_COMMANDS):
        control.queue_command("shop1", "zoom_out")
    assert control.queue_command("shop1", "zoom_out")[0] == 429

    # Extension hỏi lại khi trang không đổi: giữ QR đã có.
    control.set_page({"kind": "qr", "qr": QR_PNG, "code": "QSA-ASG-DGIE"})
    assert control.set_page({"kind": "qr", "same": True})
    assert control.snapshot()["page"]["code"] == "QSA-ASG-DGIE"

    control.stop()
    assert control._nav == {} and control._commands == []
    assert "nav" not in control.snapshot()


def test_cancel_stops_browser(
    fake_login: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(control, "_vnc_ready", lambda: True)
    control.start("shop1")
    proc = control._proc
    state = control.stop()
    assert state["status"] == "cancelled"
    assert proc.poll() is not None
    time.sleep(0.2)  # watcher không ghi đè trạng thái đã huỷ
    assert control.snapshot()["status"] == "cancelled"


def test_fbweb_target_writes_to_its_own_volume(
    fake_login: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(control, "_vnc_ready", lambda: True)
    monkeypatch.setattr(control, "FBWEB_LOGINS_DIR", tmp_path / "missing")
    assert control.start("owner", "fbweb")[0] == 501  # chưa gắn volume

    logins = tmp_path / "fbweb"
    logins.mkdir()
    monkeypatch.setattr(control, "FBWEB_LOGINS_DIR", logins)
    status, state = control.start("owner", "fbweb")
    assert status == 202 and state["target"] == "fbweb"
    # Cùng tên nhưng là phiên Facebook cá nhân: phiên khác.
    assert control.start("owner", "facebook")[0] == 409
    assert control.start("owner", "fbweb")[0] == 200
    _wait(lambda: (tmp_path / "config_path").exists())
    assert (tmp_path / "config_path").read_text() == str(
        logins / "owner" / "config.json"
    )
    fake_login.write_text("1")
    _wait(lambda: control.snapshot()["status"] == "success")
    assert control.snapshot()["target"] == "fbweb"


def test_handoff_keeps_the_cookie_off_the_bot_volume_and_gives_it_once(
    fake_login: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # omi (D28): the bot runs in its own container, so the cookie waits in tmpfs for the gateway.
    handoff = tmp_path / "handoff"
    monkeypatch.setattr(control, "HANDOFF_DIR", handoff)
    monkeypatch.setattr(control, "_vnc_ready", lambda: True)
    assert control.start("uat.shop2", "facebook")[0] == 202
    _wait(lambda: (tmp_path / "config_path").exists())
    assert (tmp_path / "config_path").read_text() == str(
        handoff / "uat.shop2" / "config.json"
    )
    fake_login.write_text("1")
    _wait(lambda: control.snapshot()["status"] == "success")

    (handoff / "uat.shop2").mkdir(parents=True, exist_ok=True)
    (handoff / "uat.shop2" / "config.json").write_text(
        '{"cookies": "c_user=1; xs=x;"}', encoding="utf-8"
    )
    assert control.take_cookie("uat.other") is None
    assert control.take_cookie("uat.shop2") == "c_user=1; xs=x;"
    assert control.take_cookie("uat.shop2") is None  # once
    assert not (handoff / "uat.shop2").exists()


def test_no_handoff_dir_gives_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(control, "HANDOFF_DIR", None)
    assert control.take_cookie("uat.shop2") is None


def test_handoff_refuses_fanpage_web_without_its_volume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # /fbweb exists in the image: without FBWEB_LOGINS_DIR set (no volume mounted there) the
    # cookie would be lost with the container.
    monkeypatch.setattr(control, "HANDOFF_DIR", tmp_path / "handoff")
    monkeypatch.setattr(control, "FBWEB_LOGINS_DIR", tmp_path)
    monkeypatch.setattr(control, "FBWEB_MOUNTED", False)
    status, body = control.start("owner", "fbweb")
    assert status == 400 and "Fanpage Web" in body["error"]
    assert control.snapshot()["status"] != "running"


def test_handoff_writes_fanpage_web_to_the_clinics_volume(
    fake_login: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # omi-host mounts the clinic's Fanpage Web volume and sets FBWEB_LOGINS_DIR: the session goes
    # there for the clinic's agent, never through the handoff (which is for fb-bot containers).
    monkeypatch.setattr(control, "_vnc_ready", lambda: True)
    handoff = tmp_path / "handoff"
    logins = tmp_path / "fbweb"
    logins.mkdir()
    monkeypatch.setattr(control, "HANDOFF_DIR", handoff)
    monkeypatch.setattr(control, "FBWEB_LOGINS_DIR", logins)
    monkeypatch.setattr(control, "FBWEB_MOUNTED", True)
    status, state = control.start("vetgo-test.owner", "fbweb")
    assert status == 202 and state["target"] == "fbweb"
    _wait(lambda: (tmp_path / "config_path").exists())
    assert (tmp_path / "config_path").read_text() == str(
        logins / "vetgo-test.owner" / "config.json"
    )
    fake_login.write_text("1")
    _wait(lambda: control.snapshot()["status"] == "success")
    assert not handoff.exists() or not any(handoff.iterdir())
    assert control.take_cookie("vetgo-test.owner") is None


def test_wrong_account_is_reported_with_the_scripts_message(
    fake_login: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "wrong_account.py"
    script.write_text(
        "import sys\n"
        "print('[login] Sai tài khoản Facebook: phiên này gắn với tài khoản Facebook ID 1, "
        "vừa đăng nhập tài khoản khác (ID 2).', flush=True)\n"
        "sys.exit(3)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(control, "SCRIPT", script)
    monkeypatch.setattr(control, "_vnc_ready", lambda: True)
    control.start("vetgo-test.owner")
    _wait(lambda: control.snapshot()["status"] == "error")
    message = control.snapshot()["message"]
    assert message.startswith("Phiên này gắn với tài khoản Facebook ID 1")
    assert "ID 2" in message


def _import(account: str, **payload: Any) -> tuple[int, dict[str, Any]]:
    body = {"cookie": "c_user=5; xs=a;", "user_agent": "UA141", "sec_ch_ua": "CH141"}
    body.update(payload)
    return control.import_fbweb(account, body)


def test_fbweb_import_writes_the_session_with_the_bots_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    logins = tmp_path / "fbweb"
    logins.mkdir()
    monkeypatch.setattr(control, "FBWEB_LOGINS_DIR", logins)
    monkeypatch.setattr(control, "HANDOFF_DIR", tmp_path / "handoff")
    monkeypatch.setattr(control, "FBWEB_MOUNTED", True)

    assert _import("vetgo-test.acc", only_existing=True)[0] == 404
    assert _import("vetgo-test.acc")[0] == 200
    path = logins / "vetgo-test.acc" / "config.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved == {
        "cookies": "c_user=5; xs=a;",
        "user_agent": "UA141",
        "sec_ch_ua": "CH141",
    }
    assert path.stat().st_mode & 0o777 == 0o600

    # Kênh vừa đăng nhập lại: cập nhật phiên đã có, giữ khoá tài khoản.
    assert (
        _import("vetgo-test.acc", cookie="c_user=5; xs=b;", only_existing=True)[0]
        == 200
    )
    status, body = _import("vetgo-test.acc", cookie="c_user=6; xs=c;")
    assert status == 409 and "ID 5" in body["error"] and "ID 6" in body["error"]
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["cookies"] == "c_user=5; xs=b;"
    assert _import("vetgo-test.acc", cookie="xs=a;")[0] == 400
    assert _import("vetgo-test.acc", user_agent="")[0] == 400


def test_fbweb_import_needs_the_clinics_volume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(control, "FBWEB_LOGINS_DIR", tmp_path / "fbweb")
    monkeypatch.setattr(control, "HANDOFF_DIR", tmp_path / "handoff")
    monkeypatch.setattr(control, "FBWEB_MOUNTED", False)
    assert _import("vetgo-test.acc")[0] == 501
