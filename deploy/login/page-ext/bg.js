// Chuyển trạng thái trang từ content script tới control.py (127.0.0.1:6078, chỉ trong container).
// Content script không gọi thẳng localhost được (trang facebook.com chặn), service worker thì được.
//
// Trang Facebook đòi xác minh (captcha, checkpoint): phóng to tab, vì khung trình duyệt nhìn qua noVNC
// (1280x800 thu nhỏ vào app, nhất là trên điện thoại) làm captcha quá nhỏ. Zoom của trình duyệt, chỉ tab
// này, không sửa trang; trang khác trở về 100%. 125%: khung chọn hình của reCAPTCHA vẫn vừa chiều cao 800.
const VERIFY_ZOOM = 1.25;
const zoomOf = new Map();

async function zoomFor(tabId, kind) {
  const want = kind === "verify" ? VERIFY_ZOOM : 1;
  if (zoomOf.get(tabId) === want) return;
  zoomOf.set(tabId, want);
  try {
    await chrome.tabs.setZoomSettings(tabId, { scope: "per-tab" });
    await chrome.tabs.setZoom(tabId, want);
  } catch {
    zoomOf.delete(tabId); // tab vừa đóng / đổi trang: lần báo sau thử lại
  }
}

chrome.runtime.onMessage.addListener((state, sender) => {
  if (sender.tab?.id !== undefined) zoomFor(sender.tab.id, state?.kind);
  fetch("http://127.0.0.1:6078/page", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(state),
  }).catch(() => {});
});
