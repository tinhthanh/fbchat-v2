// Cầu nối giữa trình duyệt đăng nhập và control.py (127.0.0.1:6078, chỉ trong container):
// - content script báo bước đăng nhập (POST /page); trả lời có thể kèm lệnh của app (tải lại, trở lại, zoom);
// - tab đổi địa chỉ, tiêu đề, đang tải: POST /nav, để app vẽ thanh tab và thanh địa chỉ như trình duyệt thật.
// Trang Facebook đòi xác minh: tự phóng tab 125% (zoom của trình duyệt, chỉ tab này, không sửa trang),
// vì khung nhìn qua noVNC thu nhỏ làm captcha quá nhỏ; 125% thì khung chọn hình vẫn vừa chiều cao 800.
const CONTROL = "http://127.0.0.1:6078";
const VERIFY_ZOOM = 1.25;
const ZOOM_STEPS = [0.75, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2];
const kindOf = new Map();
const zoomOf = new Map();

const post = (path, body) =>
  fetch(CONTROL + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

async function setZoom(tabId, factor) {
  zoomOf.set(tabId, factor);
  try {
    await chrome.tabs.setZoomSettings(tabId, { scope: "per-tab" });
    await chrome.tabs.setZoom(tabId, factor);
  } catch {
    zoomOf.delete(tabId); // tab vừa đóng / đổi trang
  }
  reportNav(tabId);
}

// Bước đổi thì đặt zoom tự động; người dùng tự chỉnh thì giữ tới bước sau.
function autoZoom(tabId, kind) {
  if (kindOf.get(tabId) === kind) return;
  kindOf.set(tabId, kind);
  setZoom(tabId, kind === "verify" ? VERIFY_ZOOM : 1);
}

async function run(tabId, command) {
  const zoom = zoomOf.get(tabId) ?? 1;
  const next = (dir) => ZOOM_STEPS[Math.min(ZOOM_STEPS.length - 1, Math.max(0, ZOOM_STEPS.findIndex((z) => z >= zoom - 0.001) + dir))];
  switch (command) {
    case "reload":
      return chrome.tabs.reload(tabId, { bypassCache: false });
    case "back":
      return chrome.tabs.goBack(tabId).catch(() => {});
    case "zoom_in":
      return setZoom(tabId, next(1));
    case "zoom_out":
      return setZoom(tabId, next(-1));
    case "zoom_reset":
      return setZoom(tabId, kindOf.get(tabId) === "verify" ? VERIFY_ZOOM : 1);
  }
}

chrome.runtime.onMessage.addListener((state, sender) => {
  const tabId = sender.tab?.id;
  if (tabId !== undefined) autoZoom(tabId, state?.kind);
  post("/page", state)
    .then((r) => (r.status === 200 ? r.json() : null))
    .then((answer) => {
      for (const command of answer?.commands ?? []) if (tabId !== undefined) run(tabId, command);
    })
    .catch(() => {});
});

// Thanh địa chỉ của app: tên miền, đường dẫn (không query: có thể mang token), tiêu đề, đang tải, zoom.
async function reportNav(tabId) {
  try {
    const tab = await chrome.tabs.get(tabId);
    const u = new URL(tab.url || tab.pendingUrl || "about:blank");
    post("/nav", {
      host: u.protocol.startsWith("http") ? u.hostname : "",
      path: u.protocol.startsWith("http") ? u.pathname : "",
      secure: u.protocol === "https:",
      title: tab.title || "",
      loading: tab.status === "loading",
      zoom: zoomOf.get(tabId) ?? 1,
    }).catch(() => {});
  } catch {
    // tab vừa đóng
  }
}

chrome.tabs.onUpdated.addListener((tabId, change) => {
  if (change.status || change.url || change.title) reportNav(tabId);
});
