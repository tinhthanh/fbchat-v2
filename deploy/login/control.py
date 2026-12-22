"""Dịch vụ trình duyệt đăng nhập Facebook theo yêu cầu (trang "Tài khoản kênh").

Chạy thường trực nhưng chỉ bật Chromium/noVNC khi gateway yêu cầu:
  POST   /session  {"account": "<tên>", "target": "facebook" | "fbweb", "proxy"?: "http://..."}
                                          -> chạy extract_cookie.py (FORCE_LOGIN=1)
  "proxy": cửa ra của tài khoản (omnichannel D45), Chromium ra Facebook qua đó; "" là không proxy;
  không gửi thì dùng FB_PROXY của container.
  GET    /session                         -> {"account", "target", "status", "message"}
  DELETE /session                         -> dừng phiên đang chạy
noVNC (cổng 6080) chỉ tồn tại khi có phiên; gateway proxy nó sau khi kiểm tra quyền
admin Libredesk. Mỗi lúc một phiên (một màn hình ảo), hồ sơ Chromium được xoá trước
mỗi phiên để tài khoản sau không nhận nhầm cookie của tài khoản trước.
target "facebook" (mặc định) ghi cookie cho fb-bot (/data/accounts/<tên>), "fbweb"
ghi cho agent Fanpage Web (FBWEB_LOGINS_DIR/<tên>, volume riêng; omnichannel D18).

Giao cookie (omi, omnichannel D28: mỗi tài khoản Facebook một container và một volume): với LOGIN_HANDOFF_DIR,
target "facebook" không ghi vào volume của bot mà vào LOGIN_HANDOFF_DIR/<tên>/config.json (tmpfs,
0600); gateway lấy một lần rồi đưa vào container của tài khoản:
  POST   /session/cookie {"account": "<tên>"} -> {"cookie": "..."}, rồi xoá; 404 nếu không có
Ở chế độ này target "fbweb" chỉ nhận khi FBWEB_LOGINS_DIR được đặt rõ (omi-host gắn volume phiên
Fanpage Web của phòng khám ở đó, omnichannel docs/plan-omi-fbweb-sms.md): thư mục /fbweb có sẵn trong
image, không gắn volume thì cookie nằm trong container và mất khi container bị xoá.
Bước đăng nhập đang hiện (omnichannel: màn đăng nhập Facebook từng bước): extension page-ext trong Chromium
báo về 127.0.0.1:6078 POST /page {kind: qr|login|verify|other, qr, code}; GET /session thêm "page" khi trang
còn báo (QR và mã để app hiện ngay, không phải mở khung trình duyệt; verify thì app mở khung để người dùng làm).
Cổng 6078 chỉ nghe trong container. Không bao giờ in cookie, QR hay mã ra log.

Khung "máy tính đám mây" của app (thanh tab, thanh địa chỉ như trình duyệt thật): extension báo POST /nav
{host, path, secure, title, loading, zoom} (đường dẫn không có query); GET /session thêm "nav". App gửi lệnh
POST /session/command {account, action: reload|back|zoom_in|zoom_out|zoom_reset} (token gateway); extension
nhận lệnh trong câu trả lời của lần báo /page kế tiếp (mỗi giây).
"""

from __future__ import annotations

import hmac
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from proxy_relay import parse_proxy  # noqa: E402

PORT = int(os.environ.get("CONTROL_PORT", "6079"))
TOKEN = os.environ.get("GATEWAY_TOKEN", "")
SCRIPT = Path(__file__).with_name("extract_cookie.py")
PROFILE_DIR = Path(os.environ.get("CHROMIUM_PROFILE", "/tmp/chromium-profile"))
ACCOUNT_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
MAX_BODY = 16384  # /fbweb/import mang cả cookie Facebook
VNC_PORT = 6080
FBWEB_LOGINS_DIR = Path(os.environ.get("FBWEB_LOGINS_DIR", "/fbweb"))
# Đặt rõ FBWEB_LOGINS_DIR: có volume phiên Fanpage Web gắn vào (bắt buộc khi giao cookie).
FBWEB_MOUNTED = "FBWEB_LOGINS_DIR" in os.environ
_handoff = os.environ.get("LOGIN_HANDOFF_DIR", "")
HANDOFF_DIR: Path | None = Path(_handoff) if _handoff else None
TARGETS = ("facebook", "fbweb")
PAGE_PORT = int(os.environ.get("PAGE_PORT", "6078"))
PAGE_KINDS = ("qr", "login", "verify", "other")
# Extension nhắc lại mỗi 10 giây; quá lâu không báo (Chromium đang đóng, trang treo) thì thôi coi là còn.
PAGE_FRESH_SECONDS = 25
MAX_PAGE_BODY = 262144
# QR chưa vẽ xong là PNG trắng vài KB: chưa coi là có QR.
MIN_QR_LENGTH = 4000
CODE_PATTERN = re.compile(r"^[A-Z0-9]{3,4}(?:-[A-Z0-9]{3,4}){2,3}$")
HOST_PATTERN = re.compile(r"^[a-z0-9.-]{1,253}$")
COMMANDS = ("reload", "back", "zoom_in", "zoom_out", "zoom_reset")
MAX_COMMANDS = 5

_lock = threading.Lock()
_proc: subprocess.Popen[bytes] | None = None
_state: dict[str, Any] = {
    "account": "",
    "target": "facebook",
    "status": "idle",
    "message": "",
    "at": 0.0,
}
# Bước đăng nhập extension báo gần nhất của phiên đang chạy ({kind, at, qr, code}); xoá khi phiên đổi.
_page: dict[str, Any] = {}
# Tab đang mở (extension báo): địa chỉ, tiêu đề, đang tải, zoom; lệnh của app chờ extension lấy.
_nav: dict[str, Any] = {}
_commands: list[str] = []


def log(message: str) -> None:
    print(f"[control] {message}", flush=True)


def _set(
    status: str, message: str, account: str | None = None, target: str | None = None
) -> None:
    if account is not None:
        _state["account"] = account
    if target is not None:
        _state["target"] = target
    _state.update(status=status, message=message, at=time.time())


# extract_cookie.py in dòng này khi thấy c_user/xs và đóng Chromium để ghi cookie
# (~30 giây, noVNC hiện "Aw, Snap!"): giao diện ẩn trình duyệt và báo đang lưu.
LOGIN_DETECTED_MARKER = "Đã phát hiện đăng nhập"
# extract_cookie.py thoát với mã này khi đăng nhập một tài khoản Facebook khác tài khoản đã gắn
# (không ghi cookie); dòng log có WRONG_ACCOUNT_MARKER là lời báo cho nhân viên.
WRONG_ACCOUNT_MARKER = "Sai tài khoản Facebook:"
WRONG_ACCOUNT_EXIT = 3


def _watch(proc: subprocess.Popen[bytes], account: str) -> None:
    assert proc.stdout is not None
    wrong_account = ""
    for raw in proc.stdout:  # log của extract_cookie.py (không chứa cookie)
        line = raw.decode("utf-8", "replace").rstrip()
        print(line, flush=True)
        if LOGIN_DETECTED_MARKER in line:
            with _lock:
                if _proc is proc and _state["status"] == "running":
                    _set("saving", "Đã đăng nhập, đang lưu cookie (khoảng 30 giây)...")
        if WRONG_ACCOUNT_MARKER in line:
            wrong_account = line.split(WRONG_ACCOUNT_MARKER, 1)[1].strip()
    code = proc.wait()
    with _lock:
        if _proc is not proc:
            return  # đã bị dừng/thay bằng phiên khác
        if code == 0:
            _set("success", "Đã lấy được cookie, tài khoản đang kết nối.")
            log(f"Phiên {account}: đăng nhập thành công.")
        elif code == WRONG_ACCOUNT_EXIT and _state["status"] != "cancelled":
            message = wrong_account or "đăng nhập nhầm tài khoản Facebook khác."
            _set("error", message[:1].upper() + message[1:])
            log(f"Phiên {account}: đăng nhập nhầm tài khoản khác, giữ cookie cũ.")
        elif _state["status"] != "cancelled":
            _set(
                "error",
                f"Phiên đăng nhập kết thúc (mã {code}), có thể đã hết thời gian.",
            )
            log(f"Phiên {account}: kết thúc với mã {code}.")
        _page.clear()
        _nav.clear()
        _commands.clear()
        shutil.rmtree(PROFILE_DIR, ignore_errors=True)


def _vnc_ready() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", VNC_PORT), timeout=0.5):
            return True
    except OSError:
        return False


def snapshot() -> dict[str, Any]:
    """Trạng thái hiện tại; "starting" tới khi noVNC nhận kết nối (iframe tải
    trước lúc đó sẽ nhận trang lỗi và không tự tải lại)."""
    with _lock:
        state = dict(_state)
        page = dict(_page)
    if state["status"] == "running" and not _vnc_ready():
        state.update(status="starting", message="Đang mở trình duyệt...")
    if (
        state["status"] in ("running", "starting")
        and page
        and time.time() - page["at"] < PAGE_FRESH_SECONDS
    ):
        state["page"] = {k: v for k, v in page.items() if k != "at"}
    with _lock:
        nav = dict(_nav)
    if state["status"] in ("running", "starting") and nav:
        state["nav"] = {k: v for k, v in nav.items() if k != "at"}
    return state


def _running() -> bool:
    return _proc is not None and _proc.poll() is None and _state["status"] == "running"


def set_nav(payload: Any) -> bool:
    """Địa chỉ, tiêu đề tab extension báo; False nếu không có phiên đang chạy hay dữ liệu lạ."""
    if not isinstance(payload, dict):
        return False
    host = str(payload.get("host") or "").lower()
    path = str(payload.get("path") or "").split("?", 1)[0].split("#", 1)[0]
    if host and not HOST_PATTERN.match(host):
        return False
    try:
        zoom = min(5.0, max(0.25, float(payload.get("zoom") or 1)))
    except (TypeError, ValueError):
        zoom = 1.0
    nav = {
        "host": host,
        "path": path[:200] if host else "",
        "secure": bool(payload.get("secure")),
        "title": str(payload.get("title") or "")[:120],
        "loading": bool(payload.get("loading")),
        "zoom": round(zoom, 2),
    }
    with _lock:
        if not _running():
            return False
        _nav.clear()
        _nav.update(nav)
    return True


def queue_command(account: str, action: str) -> tuple[int, dict[str, Any]]:
    """Lệnh của app cho trình duyệt đang mở của account (tải lại, trở lại, zoom)."""
    if action not in COMMANDS:
        return 400, {"error": "Lệnh không hợp lệ."}
    with _lock:
        if not _running() or _state["account"] != account:
            return 409, {
                "error": "Không có trình duyệt đăng nhập đang mở cho tài khoản này."
            }
        if len(_commands) >= MAX_COMMANDS:
            return 429, {"error": "Đang chờ trình duyệt làm các lệnh trước."}
        _commands.append(action)
    return 202, {"ok": True}


def take_commands() -> list[str]:
    with _lock:
        out = list(_commands)
        _commands.clear()
    return out


def set_page(payload: Any) -> bool:
    """Bước đăng nhập extension vừa báo; False nếu không hợp lệ hay không có phiên đang chạy."""
    if not isinstance(payload, dict) or payload.get("kind") not in PAGE_KINDS:
        return False
    if payload.get("same"):
        # Extension hỏi lệnh mỗi giây mà trang không đổi: giữ QR đã có, chỉ làm mới giờ.
        with _lock:
            if not _running():
                return False
            if _page.get("kind") == payload["kind"]:
                _page["at"] = time.time()
                return True
    page: dict[str, Any] = {"kind": payload["kind"], "at": time.time()}
    if page["kind"] == "qr":
        qr, code = payload.get("qr"), payload.get("code")
        if (
            isinstance(qr, str)
            and qr.startswith("data:image/png;base64,")
            and MIN_QR_LENGTH <= len(qr) <= MAX_PAGE_BODY
            and isinstance(code, str)
            and CODE_PATTERN.match(code)
        ):
            page.update(qr=qr, code=code)
        else:
            page["kind"] = "login"  # QR chưa vẽ xong: như trang chỉ có form
    with _lock:
        if _proc is None or _proc.poll() is not None or _state["status"] != "running":
            return False
        _page.clear()
        _page.update(page)
    return True


def start(
    account: str, target: str = "facebook", proxy: str | None = None
) -> tuple[int, dict[str, Any]]:
    """proxy: cửa ra của tài khoản (omnichannel D45); None thì dùng FB_PROXY của container (có thể trống)."""
    global _proc
    if target == "fbweb" and HANDOFF_DIR is not None and not FBWEB_MOUNTED:
        return 400, {
            "error": "Trình duyệt đăng nhập của phòng khám chưa hỗ trợ Fanpage Web."
        }
    with _lock:
        running = _proc is not None and _proc.poll() is None
        if running and (_state["account"], _state["target"]) != (account, target):
            return 409, {"error": f"Đang có phiên đăng nhập cho {_state['account']}."}
        if not running:
            shutil.rmtree(PROFILE_DIR, ignore_errors=True)
            env = {**os.environ, "ACCOUNT": account, "FORCE_LOGIN": "1"}
            if proxy is not None:
                env["FB_PROXY"] = proxy
            if target == "fbweb":
                if not FBWEB_LOGINS_DIR.is_dir():
                    return 501, {
                        "error": "Chưa gắn volume phiên Fanpage Web cho fb-login-ui."
                    }
                env["CONFIG_PATH"] = str(FBWEB_LOGINS_DIR / account / "config.json")
            elif HANDOFF_DIR is not None:
                env["CONFIG_PATH"] = str(HANDOFF_DIR / account / "config.json")
            _page.clear()
            _nav.clear()
            _commands.clear()
            _proc = subprocess.Popen(
                [sys.executable, str(SCRIPT)],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            _set(
                "running",
                "Đăng nhập Facebook trong khung trình duyệt.",
                account,
                target,
            )
            threading.Thread(target=_watch, args=(_proc, account), daemon=True).start()
            log(f"Bắt đầu phiên đăng nhập cho {account}.")
    # Ngoài khóa: snapshot() tự lấy khóa.
    return (200 if running else 202), snapshot()


def take_cookie(account: str) -> str | None:
    """Cookie của lần đăng nhập xong gần nhất cho account (giao cookie), rồi xoá; None nếu không có."""
    if HANDOFF_DIR is None:
        return None
    folder = HANDOFF_DIR / account
    path = folder / "config.json"
    with _lock:
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    cookie = config.get("cookies") if isinstance(config, dict) else None
    return cookie if isinstance(cookie, str) and cookie.strip() else None


def _cookie_user(cookie: str) -> str:
    for part in cookie.split(";"):
        name, _, value = part.strip().partition("=")
        if name == "c_user" and value.isdigit():
            return value
    return ""


def import_fbweb(account: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Phiên Fanpage Web lấy từ kênh Facebook cá nhân đang chạy (gateway lấy ở fb-bot): ghi
    FBWEB_LOGINS_DIR/<tên>/config.json kèm danh tính trình duyệt của fb-bot, để agent dùng đúng
    phiên đó mà không phải đăng nhập lại. Cùng luật một phiên một tài khoản như đăng nhập bằng
    trình duyệt; only_existing: chỉ cập nhật phiên đã có (kênh cá nhân vừa đăng nhập lại).
    """
    if (HANDOFF_DIR is not None and not FBWEB_MOUNTED) or not FBWEB_LOGINS_DIR.is_dir():
        return 501, {"error": "Chưa gắn volume phiên Fanpage Web cho fb-login-ui."}
    cookie, ua, sec = (payload.get(k) for k in ("cookie", "user_agent", "sec_ch_ua"))
    if not all(isinstance(v, str) and v.strip() for v in (cookie, ua, sec)):
        return 400, {"error": "Thiếu cookie hoặc danh tính trình duyệt."}
    uid = _cookie_user(cookie)
    if not uid or "xs=" not in cookie:
        return 400, {"error": "Cookie phải có c_user và xs."}
    path = FBWEB_LOGINS_DIR / account / "config.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = None
    if not isinstance(config, dict):
        if payload.get("only_existing"):
            return 404, {"error": "Chưa có phiên Fanpage Web này."}
        config = {}
    bound = _cookie_user(str(config.get("cookies") or ""))
    if bound and bound != uid:
        return 409, {
            "error": f"Phiên Fanpage Web {account} gắn với tài khoản Facebook ID {bound}, "
            f"kênh này là tài khoản khác (ID {uid})."
        }
    config.update(cookies=cookie.strip(), user_agent=ua, sec_ch_ua=sec)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(config, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    log(f"Đã nhận phiên Fanpage Web {account} từ kênh Facebook.")
    return 200, {"ok": True}


def stop() -> dict[str, Any]:
    with _lock:
        if _proc is not None and _proc.poll() is None:
            _set("cancelled", "Đã huỷ phiên đăng nhập.")
            _proc.send_signal(signal.SIGTERM)
            try:
                _proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                _proc.kill()
            log(f"Đã huỷ phiên của {_state['account']}.")
        _page.clear()
        _nav.clear()
        _commands.clear()
        shutil.rmtree(PROFILE_DIR, ignore_errors=True)
        return dict(_state)


class Handler(BaseHTTPRequestHandler):
    server_version = "fb-login-control"

    def log_message(self, *_: Any) -> None:  # không log URL/header
        pass

    def _reply(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        ok = len(TOKEN) >= 32 and hmac.compare_digest(
            self.headers.get("Authorization", ""), f"Bearer {TOKEN}"
        )
        if not ok:
            self._reply(401, {"error": "unauthorized"})
        return ok

    def do_GET(self) -> None:  # noqa: N802
        if self.path != "/session":
            return self._reply(404, {"error": "not found"})
        if self._authorized():
            self._reply(200, snapshot())

    def do_POST(self) -> None:  # noqa: N802
        if self.path not in (
            "/session",
            "/session/cookie",
            "/session/command",
            "/fbweb/import",
        ):
            return self._reply(404, {"error": "not found"})
        if not self._authorized():
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._reply(413, {"error": "too large"})
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._reply(400, {"error": "invalid json"})
        account = payload.get("account") if isinstance(payload, dict) else None
        if not isinstance(account, str) or not ACCOUNT_PATTERN.match(account):
            return self._reply(400, {"error": "Tên tài khoản không hợp lệ."})
        if self.path == "/fbweb/import":
            return self._reply(*import_fbweb(account, payload))
        if self.path == "/session/command":
            return self._reply(
                *queue_command(account, str(payload.get("action") or ""))
            )
        if self.path == "/session/cookie":
            cookie = take_cookie(account)
            if cookie is None:
                return self._reply(404, {"error": "no cookie"})
            log(f"Đã giao cookie của {account}.")
            return self._reply(200, {"cookie": cookie})
        target = payload.get("target") or "facebook"
        if target not in TARGETS:
            return self._reply(400, {"error": "target không hợp lệ."})
        proxy = payload.get("proxy")
        if proxy is not None:
            if not isinstance(proxy, str):
                return self._reply(400, {"error": "Cửa ra không hợp lệ."})
            try:
                proxy = parse_proxy(proxy) or ""
            except ValueError as error:
                return self._reply(400, {"error": f"Cửa ra không hợp lệ: {error}."})
        self._reply(*start(account, target, proxy))

    def do_DELETE(self) -> None:  # noqa: N802
        if self.path != "/session":
            return self._reply(404, {"error": "not found"})
        if self._authorized():
            self._reply(200, stop())


class PageHandler(BaseHTTPRequestHandler):
    """POST /page từ extension trong Chromium (chỉ nghe 127.0.0.1, không cần token)."""

    server_version = "fb-login-page"

    def log_message(self, *_: Any) -> None:
        pass

    def _empty(self, status: int) -> None:
        self.send_response(status)
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        if self.path not in ("/page", "/nav"):
            return self._empty(404)
        if length > MAX_PAGE_BODY + 1024:
            return self._empty(413)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            payload = None
        if self.path == "/nav":
            return self._empty(204 if set_nav(payload) else 409)
        if not set_page(payload):
            return self._empty(409)
        commands = take_commands()
        if not commands:
            return self._empty(204)
        # Lệnh của app tới extension trong câu trả lời của lần báo trang.
        data = json.dumps({"commands": commands}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main() -> int:
    if len(TOKEN) < 32:
        log("GATEWAY_TOKEN phải dài ít nhất 32 ký tự.")
        return 1
    signal.signal(signal.SIGTERM, lambda *_: (stop(), sys.exit(0)))
    pages = ThreadingHTTPServer(("127.0.0.1", PAGE_PORT), PageHandler)
    threading.Thread(target=pages.serve_forever, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    log(f"Chờ yêu cầu đăng nhập tại :{PORT}/session")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
