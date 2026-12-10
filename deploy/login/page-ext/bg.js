// Chuyển trạng thái trang từ content script tới control.py (127.0.0.1:6078, chỉ trong container).
// Content script không gọi thẳng localhost được (trang facebook.com chặn), service worker thì được.
chrome.runtime.onMessage.addListener((state) => {
  fetch("http://127.0.0.1:6078/page", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(state),
  }).catch(() => {});
});
