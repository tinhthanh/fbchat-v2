# fbchat-v2 - Bridge E2EE

Bridge Go cho tin nhắn Messenger thường và chat cá nhân E2EE. Python chạy binary như tiến trình con: gửi JSON-RPC từng dòng qua stdin, rồi đọc kết quả và event qua stdout.

[![docs](https://img.shields.io/badge/docs-main-3b3b3b?style=flat-square)](../README.md)
[![Messaging DOCS](https://img.shields.io/badge/Messaging-DOCS-2563eb?style=flat-square)](../src/fbchat_v2/_messaging/README.md)
[![Flowchart](https://img.shields.io/badge/Flowchart-runtime-0b8ecf?style=flat-square)](../FLOWCHART.md)

> [!IMPORTANT]
> Nếu viết ứng dụng Python, dùng `await listeningE2EEEvent.connect_mqtt()`, `await listener.send_e2ee_message()` và các hàm async của `BridgeActions`. Phần stdin/stdout bên dưới dành cho việc tích hợp hoặc debug bridge trực tiếp.

## 📋 Mục lục

- [Kiến trúc](#kiến-trúc)
- [Yêu cầu](#yêu-cầu)
- [Build từ source](#build-từ-source)
- [Binary discovery và auto-download](#binary-discovery-và-auto-download)
- [Cấu hình client](#cấu-hình-client)
- [Giao thức JSON-RPC](#giao-thức-json-rpc)
- [Method hỗ trợ](#method-hỗ-trợ)
- [Event](#event)
- [Python integration](#python-integration)
- [Watchdog và shutdown](#watchdog-và-shutdown)
- [Bảo mật](#bảo-mật)
- [Test](#test)
- [Khắc phục sự cố](#khắc-phục-sự-cố)
- [Giấy phép](#giấy-phép)

---

## 🏗️ Kiến trúc

```mermaid
flowchart LR
    A[Python asyncio app] --> B[listeningE2EEEvent]
    B --> C[_BridgeProcess]
    C <--> D[stdin/stdout JSON lines]
    D <--> E[fbchat-bridge-e2ee]
    E --> F[bridge package]
    F --> G[mautrix-meta]
    G <--> H[Messenger]
```

Bridge chạy trong tiến trình riêng để:

- Tách trạng thái và giao thức E2EE khỏi tiến trình Python.
- Không để crash của bridge làm crash trực tiếp tiến trình Python.
- Dùng JSON từng dòng, thuận tiện cho việc giả lập khi test.
- Cho phép watchdog khởi động lại bridge và thiết lập lại kết nối.

`bridge-e2ee/meta` là Git submodule. `go.mod` dùng:

```go
replace go.mau.fi/mautrix-meta => ./meta
```

Build sẽ lỗi nếu thiếu thư mục `meta`.

Ở fork này submodule trỏ tới [tinhthanh/meta](https://github.com/tinhthanh/meta), nhánh `fbchat-v2`: bản mautrix/meta đang ghim (`cea2e38`) cộng commit upstream `0896a57` "e2ee-register: register without fetching ICDC". Từ khoảng 06/12/2026, Facebook trả 404 cho `fb_icdc_fetch`, nên bản cũ không đăng ký được thiết bị E2EE. Không nâng thẳng lên upstream mới hơn vì bản đó cần `encoding/json/v2` (GOEXPERIMENT hoặc Go 1.27) và 264 commit chưa thử. Khi nâng meta thì bỏ fork, trỏ lại mautrix/meta.

---

## 📦 Yêu cầu

| Thành phần | Yêu cầu |
|---|---|
| Go | 1.26.10 theo directive trong `go.mod` |
| Git | Có hỗ trợ submodule |
| Hệ điều hành | Windows, Linux hoặc macOS |
| Cookie | `c_user`, `xs`, `datr`, `fr` |

Kiểm tra toolchain:

```bash
go version
git --version
```

Nếu Go đang cài thấp hơn phiên bản ghi trong `go.mod`, lệnh build có thể bị từ chối hoặc tự tải toolchain, tùy cấu hình `GOTOOLCHAIN`.

---

## 🔨 Build từ source

### Clone có submodule

```bash
git clone --recurse-submodules https://github.com/m008v/fbchat-v2.git
cd fbchat-v2
```

Repo đã clone nhưng thiếu submodule:

```bash
git submodule update --init --recursive bridge-e2ee/meta
```

### Windows PowerShell

```powershell
Set-Location bridge-e2ee
go mod download
go test ./...
New-Item -ItemType Directory -Force ..\build | Out-Null
go build -ldflags="-s -w" -o ..\build\fbchat-bridge-e2ee.exe .
Set-Location ..
```

### Linux hoặc macOS

```bash
cd bridge-e2ee
go mod download
go test ./...
mkdir -p ../build
go build -ldflags="-s -w" -o ../build/fbchat-bridge-e2ee .
cd ..
chmod +x build/fbchat-bridge-e2ee
```

Không cần chạy `go mod tidy` mỗi lần build. Dùng `go mod download` để tải dependency mà không cập nhật `go.mod`/`go.sum`. Chỉ chạy `tidy` khi thay đổi dependency và kiểm tra diff sau đó.

### Build từ source archive không có `.gitmodules`

Fallback:

```bash
cd bridge-e2ee
git clone https://github.com/mautrix/meta.git ./meta
go mod download
mkdir -p ../build
go build -o ../build/fbchat-bridge-e2ee .
```

Để có thể build lại cùng một bản, dùng đúng revision mà submodule của repo đang trỏ tới.

---

## 🔍 Binary discovery và auto-download

Python wrapper tìm binary theo thứ tự:

1. `binary_path=` trong `listeningE2EEEvent`.
2. Biến môi trường `FBCHAT_E2EE_BIN`.
3. Source checkout dùng `build/fbchat-bridge-e2ee.exe` trên Windows hoặc
   `build/fbchat-bridge-e2ee` trên Linux/macOS.
4. Package đã cài dùng cache riêng theo version trong Local AppData (Windows)
   hoặc `${XDG_CACHE_HOME:-~/.cache}/fbchat-v2/bridge/` (Linux/macOS).
5. Auto-download release asset nếu cache mặc định chưa tồn tại hoặc không còn
   khớp checksum.

Override:

```powershell
$env:FBCHAT_E2EE_BIN = "C:\tools\fbchat-bridge-e2ee.exe"
```

```bash
export FBCHAT_E2EE_BIN=/opt/fbchat/fbchat-bridge-e2ee
```

Nếu bạn đặt `binary_path` hoặc biến môi trường nhưng file không tồn tại, wrapper báo `FileNotFoundError`, không tự tải binary khác.

Khi tự tải binary, wrapper kiểm tra:

- Chỉ gọi GitHub Releases API qua HTTPS, với tag đã chỉ định.
- Kiểm tra host HTTPS ở mọi bước chuyển hướng và asset phải thuộc đúng release/tag.
- Đọc response theo từng phần, không nạp cả file vào RAM.
- Giới hạn 200 MiB.
- Ghi file tạm rồi thay file đích bằng thao tác atomic.
- File tạm có tên duy nhất để nhiều process tải đồng thời không đè nhau.
- Chỉ tải đúng release trùng với phiên bản package Python.
- Bắt buộc có checksum SHA-256 được đóng gói độc lập trong wheel. Nếu thiếu checksum, wrapper dừng: không chạy binary trong cache được quản lý và không tải binary mới.
- Xác minh lại checksum của binary cache trước mỗi lần thực thi; cache bị sửa sẽ
  bị loại bỏ và tải lại.
- Workflow release tạo build-provenance attestation cho từng binary và manifest `SHA256SUMS`.

Source checkout không có checksum sinh sẵn nên sẽ không tự tải bridge. Hãy tự build,
đặt `FBCHAT_E2EE_BIN`, hoặc cung cấp SHA-256 tin cậy qua `FBCHAT_E2EE_SHA256`.

---

## ⚙️ Cấu hình client

RPC `newClient` nhận:

```json
{
  "cookies": {
    "c_user": "...",
    "xs": "...",
    "datr": "...",
    "fr": "..."
  },
  "platform": "facebook",
  "logLevel": "none",
  "e2eeMemoryOnly": true,
  "devicePath": "optional/path/to/device-state",
  "proxy": "http://user:pass@proxy-host:8080"
}
```

| Field | Ý nghĩa |
|---|---|
| `cookies` | Cookie cần thiết, không phải toàn bộ header raw |
| `platform` | `facebook` cho wrapper hiện tại |
| `logLevel` | `debug`, `trace`, `warn`, `error`, `none` |
| `e2eeMemoryOnly` | Không persist E2EE device state khi `true` |
| `devicePath` | Path state khi persistence được bật |
| `proxy` | Tuỳ chọn. Proxy HTTP CONNECT (`http` hoặc `https`, có cổng, không path) cho messagix (HTTP và socket), whatsmeow (socket E2EE và media) và `downloadMedia`. Sai thì `newClient` lỗi, không nối thẳng. Không có thì giữ như cũ (whatsmeow vẫn đọc `https_proxy` của môi trường). Log chỉ ghi `proxy_host`, không ghi mật khẩu |

File tại `devicePath` có thể chứa trạng thái thiết bị và phiên mã hóa. Hãy bảo vệ nó như cookie: không commit hoặc chia sẻ.

Python wrapper mặc định dùng `debug_errors=False`. Nó vẫn đọc stderr để tránh
deadlock, nhưng ẩn nội dung chẩn đoán, payload lỗi và exception. Khi bật
`debug_errors=True`, logger Go và bộ đọc stderr vẫn che cookie, token,
provider ID/JID và query string. Chỉ bật tùy chọn này khi cần debug trong môi
trường được kiểm soát.

---

## 📡 Giao thức JSON-RPC

Mỗi request là một JSON object trên đúng một dòng:

```json
{"id":1,"method":"isConnected","params":{}}
```

Kết quả thành công:

```json
{"id":1,"ok":true,"data":{"connected":true}}
```

Kết quả lỗi:

```json
{"id":1,"ok":false,"error":"not connected"}
```

Event bất đồng bộ không có request ID:

```json
{"event":{"type":"e2eeMessage","data":{"id":"...","text":"ping"}}}
```

Quy ước giao thức:

- UTF-8 JSON.
- Một object mỗi dòng.
- Request ID là số; response trả lại đúng ID đó.
- Response có `ok: true` hoặc `ok: false`.
- Event nằm trong key `event` và không có `id`.
- Không in log thường lên stdout vì sẽ phá JSON stream; log đi stderr.

Python `_BridgeProcess` giới hạn request JSON-RPC ở 150 MiB. Dữ liệu media sau khi chuyển sang base64 sẽ lớn hơn dữ liệu gốc.

---

## 🛠️ Method hỗ trợ

### Lifecycle

| Method | Mục đích |
|---|---|
| `newClient` | Tạo client với cookie/config |
| `connect` | Kết nối Messenger transport thường |
| `connectE2EE` | Bật E2EE session |
| `isConnected` | Kiểm tra trạng thái |
| `getCookies` | Cookie hiện tại của phiên `{"cookies": {...}}` (messagix cập nhật từ Set-Cookie); chưa có client thì rỗng |
| `disconnect` | Đóng client và context |

### Send thường

| Method | Mục đích |
|---|---|
| `sendMessage` | Gửi text thường |
| `sendReaction` | Reaction thường |
| `sendImage` | Gửi ảnh thường |
| `sendFile` | Gửi file thường |

### Send E2EE

| Method | Mục đích |
|---|---|
| `sendE2EEMessage` | Gửi text E2EE |
| `sendE2EEReaction` | Reaction E2EE |
| `sendE2EESticker` | Sticker E2EE |
| `sendE2EEVideo` | Video E2EE |
| `sendE2EEDocument` | Document E2EE |
| `sendE2EEAudio` | Audio/voice E2EE |
| `sendE2EEImage` | Image E2EE |

Request có `isE2EE=true` trả `ErrE2EENotConnected` nếu phiên mã hóa chưa sẵn
sàng. Bridge không tự chuyển nội dung đó sang kết nối thường.

### Mutation và state

| Method | Mục đích |
|---|---|
| `editMessage` | Sửa tin thường |
| `unsendMessage` | Thu hồi tin thường |
| `editE2EEMessage` | Sửa tin E2EE |
| `unsendE2EEMessage` | Thu hồi tin E2EE |
| `sendTypingIndicator` | Typing thường |
| `markRead` | Mark read thường |
| `sendE2EETyping` | Typing E2EE |
| `markE2EERead` | Biên nhận "đã xem" E2EE: `chatJid`, `messageIds`, `senderJid` (bắt buộc trong nhóm, trống ở chat 1-1) |

### Media download

| Method | Mục đích |
|---|---|
| `downloadMedia` | Tải media thường và trả base64 |
| `downloadE2EEMedia` | Tải, verify và giải mã media E2EE |

### Danh bạ

| Method | Mục đích |
|---|---|
| `getUserInfo` | `{"userId": <số>}`: tên, ảnh (`profilePictureUrl`), `firstName`, `username` của một user từ danh bạ Messenger (task `GetContactsFull` qua socket đang mở, giới hạn 20 giây). Dùng được cả với người không phải bạn bè. Không tìm thấy thì lỗi `user not found` |
| `getE2EEGroupInfo` | `{"chatJid": "<id>@g.us"}`: `name` và `participantCount` của nhóm E2EE, hỏi server qua socket E2EE đang mở (truy vấn mautrix-meta dùng, giới hạn 20 giây). Không có ID thành viên |

Python chưa có hàm bọc công khai cho mọi Go RPC. `BridgeActions` hỗ trợ edit, unsend, typing, mark-read, ảnh/audio E2EE, tải media và tra danh bạ (`get_user_info`), tên nhóm E2EE (`get_e2ee_group_info`). Các RPC còn lại có thể cần thêm wrapper.

---

## 📨 Event

Event lifecycle:

| Type | Ý nghĩa |
|---|---|
| `ready` | Client đã sẵn sàng |
| `e2eeConnected` | E2EE handshake hoàn tất |
| `e2eeKeyCheck` | Sau mỗi `e2eeConnected`: bridge lấy gói khoá của chính thiết bị bot từ server (tốn một one-time prekey) và so với khoá đang giữ. Chỉ có cờ `fetched`, `identityMatch`, `registrationMatch`, `signedPreKeyMatch`, `preKeyPresent`, `preKeyKnown`, `preKeyMatch` (và `error` khi không lấy được), không có khoá. Lệch thì mọi tin mở phiên người khác gửi tới đều lỗi `no_valid_session` |
| `e2eeSenderKey` | Khoá nhóm (sender key) của tin nhóm E2EE. `kind`: `message` (tin nhóm giải mã được; `retryCount` là lần gửi lại, `hasSkdm` cho biết tin có kèm khoá nhóm), `stored` (đã lưu khoá nhóm của `sender`), `failed` (không đọc hoặc lưu được khoá nhóm; `error` là nhóm lỗi), `non_group` (khoá nhóm đến trong chat 1-1, bị bỏ qua), `retry_lost` (không gửi được yêu cầu gửi lại hoặc đã hết lượt; `error`). `sender` là JID thiết bị gửi, `isFromMe` khi là thiết bị khác của chính tài khoản. Không có khoá hay nội dung tin. Tin nhóm nào cũng cần gửi lại mới giải mã được là dấu hiệu khoá nhóm không tới hoặc không được lưu |
| `reconnected` | Transport reconnect |
| `disconnected` | Mất kết nối |
| `error` | Lỗi protocol/transport, phân theo `code` (xem bên dưới) |

Sự kiện `error` theo `code`:

| `code` | Ý nghĩa |
|---|---|
| không có | Socket Messenger rớt tạm; messagix tự kết nối lại, sau đó có `reconnected` |
| `1` | Kết nối Messenger lỗi vĩnh viễn |
| `2` | Tin E2EE không giải mã được |

Sự kiện code `2` có thêm `reason`, `messageId`, `chatJid`, `senderJid`, `isGroup`, `isFromMe`, `encType` (bản mã lỗi: `pkmsg` tin mở phiên, `msg` tin thường, `skmsg` tin nhóm), và `statelessPrekeys` khi có (số tin mở phiên `pkmsg` mang `state="false"` từ thiết bị gửi đó kể từ lúc bridge chạy: whatsmeow giải mã nhưng không lưu phiên, nên nếu thiết bị gửi tiếp tục dùng phiên này thì các tin sau lỗi `no_session` hoặc `bad_mac`). `reason` lấy từ lỗi whatsmeow ghi ngay trước sự kiện `UndecryptableMessage` (`bridge/decrypt_failures.go`), kể cả khi `logLevel` là `none`:

| `reason` | Ý nghĩa |
|---|---|
| `bad_mac` | MAC không khớp: phiên Signal với thiết bị gửi đã lệch, không tự hết |
| `no_session` | Chưa có phiên Signal với thiết bị gửi |
| `no_valid_session` | Có phiên nhưng không trạng thái nào khớp với phiên thiết bị gửi đang dùng |
| `no_sender_key` | Thiếu khoá nhóm (sender key) của thiết bị gửi |
| `untrusted_identity` | Khoá danh tính của thiết bị gửi đã đổi |
| `prekey` | Lỗi prekey trong tin mở phiên |
| `too_far_in_future` | Tin vượt quá xa bộ đếm của phiên |
| `invalid_message` | Tin hỏng hoặc sai phiên bản |
| `unavailable` | Thiết bị gửi không gửi bản mã cho bridge (loại tin cố ý ẩn) |
| `other`, `unknown` | Lỗi khác, hoặc không bắt được lỗi (whatsmeow đổi chuỗi log: có test ghim) |

Python `bridge_error_label()` (trong `_listening_e2ee`) đặt nhãn log theo code này mà không in payload: `socket disconnected, reconnecting`, `undecryptable e2ee message` hoặc `bridge error (code N)`.

Log của libsignal đi qua logger của bridge (stderr, đã che secret, theo `logLevel`). Logger mặc định của libsignal in ra stdout, tức kênh JSON-RPC, nên Python từng thấy dòng `bad json`.

Message event:

| Type | Ý nghĩa |
|---|---|
| `message` | Tin thường |
| `e2eeMessage` | Tin cá nhân đã giải mã |

Bridge còn phát các event khác (xem `bridge/events.go`): `raw` (event gốc của messagix/whatsmeow, gồm bảng LightSpeed), `messageEdit`, `messageUnsend`, `reaction`, `e2eeReaction`, `typing`, `readReceipt`, `e2eeReceipt` và `deviceDataChanged`.

Ví dụ `e2eeMessage`:

```json
{
  "event": {
    "type": "e2eeMessage",
    "data": {
      "id": "message-id",
      "text": "ping",
      "timestampMs": 1710000000000,
      "senderId": "100012345678",
      "threadId": "thread-id",
      "chatJid": "100012345678@msgr",
      "senderJid": "100012345678@msgr",
      "attachments": [],
      "mentions": []
    }
  }
}
```

Bridge chờ khi kênh chuyển event sang Python đầy, thay vì tự bỏ event trong Go channel. Ứng dụng Python vẫn cần giới hạn queue và chọn cách xử lý khi queue đầy.

---

## 🐍 Python integration

### Listener async

```python
import asyncio

from fbchat_v2._messaging._listening_e2ee import listeningE2EEEvent

listener = listeningE2EEEvent(data_fb)
task = asyncio.create_task(listener.connect_mqtt())
try:
    ready = await asyncio.to_thread(
        listener.wait_until_connected,
        listener.startup_timeout,
        require_e2ee=True,
    )
    if not ready:
        raise TimeoutError("Bridge chưa sẵn sàng.")

    await listener.send_e2ee_message(
        "100012345678@msgr",
        "hello",
    )
finally:
    listener.stop()
    await task
```

### Advanced actions

```python
from fbchat_v2._messaging._bridge_actions import BridgeActions

if listener._bridge is None:
    raise RuntimeError("Bridge chưa sẵn sàng.")

actions = BridgeActions(listener._bridge)
await actions.send_e2ee_typing("100012345678@msgr", True)
await actions.unsend_e2ee_message(
    "100012345678@msgr",
    "message-id",
)
```

Ứng dụng không nên import `_BridgeProcess` trực tiếp; đây là lớp nội bộ. `BridgeActions` vẫn nhận instance bridge đang có trên listener.

---

## 🐕 Watchdog và shutdown

Các thay đổi reconnect dưới đây có từ 2.3.4. Dùng bridge cùng phiên bản với
package Python; nếu tự build, lấy cả hai từ cùng checkout.

Socket Go/whatsmeow tự nối lại khi process vẫn trả lời health check. Watchdog
Python không thay process chỉ vì socket đang offline; nó xử lý crash/RPC treo
và dùng `ReconnectPolicy` để chờ giữa các lần phục hồi. Mặc định retry lỗi mạng
không giới hạn, có jitter và delay trần; có thể cấu hình giới hạn số lần thử.

`isConnected` có thêm `nativeReconnecting`, `failureCode`, `retryable`,
`permanent`, `failureTransport`. RPC lỗi có thể trả `errorCode` và `retryable`.
Capability `structuredConnectionStatus` cho Python biết bridge hỗ trợ các field
này; protocol vẫn là 1. Auth/checkpoint, sai protocol và lỗi config là terminal,
không được giấu thành timeout mạng rồi retry cùng credential.

E2EE socket reconnect giữ device hiện tại. Sau process crash, chỉ dùng lại device
đã persist khi ứng dụng chọn `e2ee_memory_only=False` cùng `device_path`.
Memory-only không tự ghi key hoặc pair device mới: listener dừng với reason
`device_state_lost`. Cache dedupe có giới hạn và không thay thế cơ chế catch-up
của server; ứng dụng vẫn phải theo dõi queue drop/khoảng trống dữ liệu.

Ứng dụng cần theo dõi `connection_status`, listener task và lỗi terminal.
Xem [ReconnectPolicy](../DOCS.md#tự-nối-lại--source-chưa-phát-hành) để cấu hình.

Shutdown Python:

```python
listener.stop()
await listener_task
```

`_BridgeProcess.close()` gửi `disconnect`, đóng stdin, chờ tiến trình thoát và buộc dừng nếu quá thời gian. Cần hoàn tất bước này trước khi đóng event loop để không để lại tiến trình con.

---

## 🔐 Bảo mật

- Không log cookie trong request `newClient`.
- Không commit `devicePath` state.
- Không tự tải binary từ URL tùy ý.
- Không tắt TLS trong bridge hoặc Python wrapper.
- Giữ cố định revision của submodule và kiểm tra `go.sum` khi đổi dependency.
- Media key, SHA và đường dẫn mã hóa là dữ liệu nhạy cảm của tin nhắn; không đưa vào log công khai.
- Giới hạn kích thước đầu vào trước khi chuyển sang base64 để tránh dùng quá nhiều RAM.
- Không chạy bridge với quyền admin/root nếu không cần.
- Khi triển khai, đặt binary và trạng thái thiết bị trong thư mục có quyền truy cập hạn chế.

---

## 🧪 Test

```bash
cd bridge-e2ee
go test ./...
go vet ./...
```

Python wrapper:

```bash
pytest tests/ -v --tb=short
```

Khi thêm RPC:

1. Thêm case trong `main.go`.
2. Viết phần xử lý tương ứng trong `bridge/`.
3. Kiểm tra tính hợp lệ của tham số.
4. Thêm Go test.
5. Thêm hàm async hoặc wrapper Python nếu cần cung cấp cho ứng dụng.
6. Thêm test Python cho lời gọi, kết quả và lỗi bằng dữ liệu giả.
7. Cập nhật tài liệu bridge và messaging.

---

## 🩺 Khắc phục sự cố

### `bridge-e2ee/meta` không tồn tại

```bash
git submodule update --init --recursive bridge-e2ee/meta
```

Xác nhận:

```bash
git submodule status bridge-e2ee/meta
```

### Go version không phù hợp

Đọc directive:

```bash
head -n 5 bridge-e2ee/go.mod
go version
```

Trên PowerShell dùng `Get-Content bridge-e2ee\go.mod -TotalCount 5`.

### Python báo không tìm thấy binary

- Kiểm tra file trong `build/` có đúng tên theo hệ điều hành hay không.
- Kiểm tra execute bit trên Unix.
- Kiểm tra `FBCHAT_E2EE_BIN` có trỏ tới đường dẫn cũ không.
- Nếu đã chỉ định đường dẫn riêng, wrapper không tự tải binary khác.

### Bridge start nhưng không ready

- Cookie thiếu `c_user`, `xs`, `datr`, `fr`.
- Tài khoản checkpoint.
- Binary và mã nguồn Python khác phiên bản.
- Mạng chặn kết nối Messenger.
- `connectE2EE` lỗi trong stderr.

### `coroutine '_BridgeProcess.call' was never awaited`

Bạn đang gọi RPC async như hàm đồng bộ. Dùng `await bridge.call(...)`; phần blocking nội bộ dùng `call_blocking(...)`.

### Bridge stdout có JSON lỗi

Có log hoặc nội dung debug bị in ra stdout. Chuyển chúng sang stderr; stdout chỉ dành cho các dòng JSON của giao thức.

### Media request vượt giới hạn

Base64 làm payload lớn hơn file gốc. Giảm kích thước file, dùng luồng upload khác hoặc bổ sung RPC truyền theo từng phần. Tăng giới hạn request cũng làm tăng lượng RAM cần dùng.

---

## 📜 Giấy phép

Thư mục `bridge/` có code dẫn xuất từ [`meta-messenger.js`](https://github.com/yumi-team/meta-messenger.js) và sử dụng [`mautrix-meta`](https://github.com/mautrix/meta) cùng các dependency có giấy phép riêng.

Xem file [LICENSE](../LICENSE), license trong submodule và header source trước khi phân phối binary. `main.go` và Python wrapper là phần tích hợp của dự án `fbchat-v2`.
