# Xác thực Phiên Quản Trị Web (Single-Admin `WebAdminAuth`)

Chúng tôi bảo vệ Bảng Điều Khiển Web bằng mô hình Single-Admin (`WebAdminAuth`) tương tự `auto-linhvuong-tq`: lưu mật khẩu băm `PBKDF2-HMAC-SHA256` (200.000 vòng) cùng `session_secret` trong `web_auth.json` (`chmod 600`), cấp cookie phiên `dthienha_admin_session` (`HttpOnly`, `SameSite=Lax`, ký HMAC-SHA256, hạn 7 ngày, tự bật cờ `Secure` khi chạy qua HTTPS hoặc reverse proxy gửi `X-Forwarded-Proto: https`). Toàn bộ `/api/*` nghiệp vụ và endpoint WebSocket `/ws` (đóng mã `4401` khi chưa xác thực) đều yêu cầu **Phiên Quản Trị Web**, chỉ mở công khai `/`, `/static/*`, `/api/health`, `/api/auth/status`, `/api/auth/login` và `/api/auth/logout`. Xác thực được bật mặc định trên mọi địa chỉ; lần chạy đầu tiên không có `DTHIENHA_WEB_PASSWORD` sẽ tự sinh mật khẩu ngẫu nhiên và in một lần ra console, còn cờ `--no-auth` chỉ có hiệu lực khi bind loopback (`127.0.0.1`, `localhost`, `::1`).

## Considered Options

- **Giữ Web Dashboard mở hoàn toàn không cần đăng nhập**: Thuận tiện khi chạy nội bộ nhưng rủi ro nghiêm trọng khi triển khai trên Python container hoặc bind `0.0.0.0`, khiến bất kỳ ai cùng mạng đều xem được trạng thái và điều khiển tài khoản game.
- **Đặt mật khẩu mặc định cố định hoặc mở trang tạo mật khẩu công khai lần đầu**: Dễ bị chiếm quyền quản trị nếu người dùng quên đổi mật khẩu hoặc truy cập chậm hơn kẻ tấn công khi mới mở cổng.
- **Bổ sung thêm `CredentialVault` để lưu mật khẩu game**: Không cần thiết cho **D-Game: Thiên Hạ** vì trò chơi dùng Cloudflare Turnstile và dự án đã có **Kho Phiên cục bộ** tách biệt dành riêng cho cookie phiên game.

## Consequences

- Mọi kết nối chưa có cookie hợp lệ nhận `401` từ `/api/*` và mã đóng `4401` từ `/ws`; giao diện tự dọn timer/WebSocket và quay về màn hình `#admin-login-view`.
- Khi chạy trong container hoặc tự động hóa triển khai, chỉ cần đặt biến môi trường `DTHIENHA_WEB_PASSWORD` (tùy chọn `DTHIENHA_WEB_USERNAME`, `DTHIENHA_WEB_SECRET`, `DTHIENHA_WEB_COOKIE_SECURE`); mật khẩu từ biến môi trường luôn ưu tiên hơn `web_auth.json`.
- Tệp `dthienha/web/app.py` dùng nạp lười `app` (PEP 562 `__getattr__`) để tránh tự sinh `web_auth.json` ở thư mục gốc khi chạy kiểm thử hoặc import mô-đun.
