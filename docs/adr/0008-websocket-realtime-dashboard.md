# WebSocket Realtime cho Web Dashboard qua `WorkspaceManager` và `WebSocketHub`

Chúng tôi triển khai tầng đẩy sự kiện thời gian thực cho Web Dashboard theo đúng kiến trúc của `auto-linhvuong-tq`: event bus đồng bộ trong `WorkspaceManager` (`subscribe` / `unsubscribe` / `_broadcast`) nối vào `WebSocketHub` (`publish_from_thread` qua `loop.call_soon_threadsafe`) và endpoint FastAPI `@app.websocket("/ws")`. Kết nối phát các nhóm sự kiện `connected`, `accounts_changed`, `status_changed`, `log`, `logs_cleared`, `profile_updated`, `state_updated` và `browser_login_updated`, duy trì nhịp keepalive `ping`/`pong` mỗi 25 giây, tự kết nối lại sau 3 giây, và dùng `NoCacheStaticFiles` cho `/static` để trình duyệt luôn nạp bản `app.js`/`styles.css` mới nhất.

## Considered Options

- **Giữ cơ chế polling HTTP mỗi 3 giây cho `/api/accounts` và `/logs`**: Đơn giản nhưng gây trễ hiển thị nhật ký/trạng thái tác vụ, tạo request thừa liên tục và dễ ghi đè DOM khi người dùng đang thao tác.
- **Thêm WebSocket riêng vào từng route tác vụ hoặc từng tài khoản**: Phân mảnh quản lý kết nối, khó đồng bộ danh sách tài khoản và tiến trình đăng nhập trình duyệt xuyên tab.
- **Bổ sung thêm lớp mật khẩu `WebAdminAuth` cùng đợt với WebSocket**: Vượt phạm vi yêu cầu hiện tại; `/ws` giữ cùng mức truy cập mở cục bộ như các endpoint `/api/*` sẵn có.

## Consequences

- Khi `WS: Realtime` đang kết nối, trình duyệt ngừng polling `/api/accounts`, `/logs` và trạng thái job đăng nhập trình duyệt; chỉ giữ fallback polling khi mất kết nối WS (`WS: Mất kết nối`) và giữ refresh 3 giây riêng cho dữ liệu trận trực tiếp trên tab **Chiến Trường** khi đang mở.
- Khi người dùng tự lưu hồ sơ ở tab hiện tại, cơ chế chống vọng (`pendingSelfProfileUpdates`) bỏ qua lượt `renderActiveTab()` từ sự kiện `profile_updated` dội lại để không làm mất tiêu điểm ô nhập liệu; các tab hoặc thiết bị khác vẫn được cập nhật đồng bộ.
- Các sự kiện `AccountSession._emit` và `WorkspaceManager._broadcast` luôn được gọi sau khi giải phóng lock để tránh deadlock và cô lập lỗi giữa các listener.
- Không thêm gói phụ thuộc mới (`uvicorn[standard]` đã bao gồm hỗ trợ WebSocket) và giữ `GLOSSARY.md` chỉ chứa thuật ngữ nghiệp vụ game.
- Từ [ADR 0009](0009-web-admin-authentication.md), endpoint `/ws` được bảo vệ bởi **Phiên Quản Trị Web** và đóng với mã `4401` khi chưa xác thực.
