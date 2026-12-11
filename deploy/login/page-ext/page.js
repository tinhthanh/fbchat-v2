// Nhận dạng bước đăng nhập Facebook đang hiện, để giao diện omi hiện QR và mã ngay trong app,
// và chỉ mở khung trình duyệt (noVNC) khi Facebook cần người dùng thao tác (mật khẩu, captcha,
// checkpoint, 2FA). Chạy trong vùng riêng của extension: trang không thấy, không đổi gì trên trang.
//
// kind:
//   qr      trang đăng nhập có mã QR và mã chữ (đăng nhập bằng điện thoại)
//   login   trang đăng nhập không có QR (chỉ form mật khẩu)
//   verify  Facebook đòi xác minh: checkpoint, captcha, mã 2FA, xác nhận thiết bị
//   other   trang khác (đã vào, đang chuyển trang...)
(() => {
  const CODE = /^[A-Z0-9]{3,4}(?:-[A-Z0-9]{3,4}){2,3}$/;
  const VERIFY_PATH = /\/(checkpoint|two_step_verification|two_factor|auth_platform|recover|login\/device-based|confirmemail|captcha)/i;
  const VERIFY_FRAME = /captcha|arkose|funcaptcha|recaptcha/i;

  // Mã chữ cạnh QR (vd. "QSA-ASG-DGIE"): một phần tử lá chỉ chứa đúng mã.
  function findCode() {
    for (const el of document.querySelectorAll("span, div, strong, b, p")) {
      if (el.children.length) continue;
      const text = (el.textContent || "").trim();
      if (CODE.test(text)) return text;
    }
    return "";
  }

  // QR: canvas vuông, đủ lớn, đang hiện.
  function findQr() {
    for (const canvas of document.querySelectorAll("canvas")) {
      const r = canvas.getBoundingClientRect();
      if (r.width < 120 || Math.abs(r.width - r.height) > 8) continue;
      try {
        return canvas.toDataURL("image/png");
      } catch {
        return "";
      }
    }
    return "";
  }

  function detect() {
    const path = location.pathname;
    const verifyFrame = [...document.querySelectorAll("iframe")].some((f) => VERIFY_FRAME.test(f.src || ""));
    if (VERIFY_PATH.test(path) || verifyFrame) return { kind: "verify", path };
    const password = !!document.querySelector('input[name="pass"], input[type="password"]');
    if (password) {
      const qr = findQr();
      const code = findCode();
      if (qr && code) return { kind: "qr", path, qr, code };
      return { kind: "login", path };
    }
    return { kind: "other", path };
  }

  let last = "";
  let lastSent = 0;
  function tick() {
    const state = detect();
    const key = JSON.stringify(state);
    // Gửi khi đổi; không đổi thì vẫn hỏi mỗi giây một lần (lệnh của app tới qua câu trả lời), nhưng không kèm
    // ảnh QR (nặng) nếu QR không đổi.
    if (key === last && Date.now() - lastSent < 10000) {
      try {
        chrome.runtime.sendMessage({ kind: state.kind, path: state.path, same: true });
      } catch {
        // extension vừa tải lại
      }
      return;
    }
    last = key;
    lastSent = Date.now();
    try {
      // Gửi cả khi không đổi (mỗi giây một lần, nhẹ): câu trả lời mang lệnh của app (tải lại, zoom...).
      chrome.runtime.sendMessage(state);
    } catch {
      // Extension vừa tải lại: lần sau gửi tiếp.
    }
  }
  tick();
  setInterval(tick, 1000);
})();
