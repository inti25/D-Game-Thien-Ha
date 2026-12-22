# Gia hạn Phiên 3 lớp, dừng an toàn khi `SESSION_REPLACED` và tự chạy lại tác vụ

Chúng tôi triển khai cơ chế **Gia hạn Phiên** gồm 3 lớp hợp lệ: (1) tự động ghi lại `Set-Cookie` xoay vòng vào **Kho Phiên cục bộ**, (2) luồng giữ nhịp kiểm tra định kỳ qua `/account {"op": "me"}` trên máy chủ trò chơi, và (3) tự phục hồi single-flight một lần khi `DThienHaGateway` gặp lỗi `401/403` trên `/api/state`. Trạng thái **Hết hạn Phiên** chỉ được xác định từ phản hồi thực tế của máy chủ trò chơi (`/api/*` trả `401` hoặc `403` trên `state`, hoặc `/account {"op": "me"}` trả `user: null` / `SESSION_REPLACED`), tuyệt đối không suy diễn từ đồng hồ hết hạn cục bộ hay các lỗi `403` dành riêng cho trang chủ (như `op: "watch"`, `"sessions"`, `"enter"` trên `play.dgamethienha.xyz`). Khi đã đánh dấu hết hạn, `DThienHaGateway` chặn ngay mọi lời gọi `/api/*` tiếp theo từ các tác vụ đang chạy dở để tránh tiếp tục thao tác sau khi dừng. Khi máy chủ trả mã `SESSION_REPLACED` (phiên bị thay thế bởi thiết bị khác) hoặc khi cookie tài khoản hết hạn hẳn, công cụ dừng an toàn, không giành lại phiên và không tự bật trình duyệt bất ngờ.

## Considered Options

- **Tự gọi `enter → exchange` giành lại phiên kể cả khi gặp `SESSION_REPLACED`**: Vì game chỉ cho phép 1 phiên/tài khoản, việc này sẽ liên tục đá văng thiết bị người chơi đang mở game và tạo vòng lặp xung đột vô tận.
- **Tự động mở cửa sổ Chrome/Edge ngay khi hết hạn cứng**: Gây gián đoạn khi người dùng đang làm việc trên Desktop và không hoạt động được trên container Linux không có giao diện đồ họa.
- **Chỉ lưu cookie một lần khi đăng nhập**: Làm mất các cookie xoay vòng do máy chủ cấp trong quá trình chạy và khiến công cụ ngừng sớm dù phiên vẫn có thể tự gia hạn hợp lệ.

## Consequences

- Mọi giao diện (Web Dashboard, Desktop GUI và CLI) đều dùng chung cơ chế tự phục hồi `401/403` và tự lưu cookie xoay vòng ở tầng `DThienHaGateway`.
- Khi hết hạn cứng hoặc bị `SESSION_REPLACED`, công cụ ghi nhớ các tác vụ đang chạy, chuyển trạng thái sang `🟠 Hết hạn phiên`, và chỉ tự động khởi chạy lại chúng sau khi người dùng chủ động đăng nhập lại (tùy chọn `auto_resume_tasks` trong `profile.session`).
- Công cụ tuyệt đối không tự giải hay vượt qua Cloudflare Turnstile khi cookie tài khoản đã hết hiệu lực hoàn toàn.
