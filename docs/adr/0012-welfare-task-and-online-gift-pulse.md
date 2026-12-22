# Tác vụ Phúc lợi độc lập quản lý Bổng lộc và Quà Online

Chúng tôi tách **Phúc lợi** thành tác vụ nền độc lập (`welfare` / `WelfareTask`), tự động đồng bộ theo đúng 2 checkbox (**Bổng lộc** và **Quà Online**, mặc định đều bật `True`) đặt gọn trong khối *Điều khiển Nội Chính* mà không thêm nút Bật/Tắt hay dòng trạng thái riêng. Tác vụ gửi nhịp `POST /api/gifts/pulse` kèm `visit` UUID định kỳ (~15 giây) và gửi `closing: true` khi dừng để máy chủ tích lũy chính xác thời gian online, đồng thời chủ động giới hạn phạm vi ở **Bổng lộc** (`POST /api/lord/stipend`) và **Quà Online** (`POST /api/gifts/claim` với `kind="online"`).

Khi cả hai mục được bật đã hoàn tất trong ngày, tác vụ chuyển sang chế độ chờ nhẹ (không gửi thêm HTTP request) cho đến qua mốc `00:00` giờ Việt Nam hoặc `resetAt` của máy chủ để tự động nhận tiếp ngày mới.

## Considered Options

- **Gộp vào vòng giữ phiên (`keepalive`) hoặc tác vụ Xây dựng**: Làm lẫn trách nhiệm giữa gia hạn phiên/xây dựng với nhịp tích lũy `gifts/pulse`, khó tắt/bật độc lập khi người dùng chỉ muốn nhận một loại phúc lợi.
- **Tự động nhận cả Quà Đăng nhập 7 ngày (`login`) và Quà Mở server (`opening`)**: Quà mở server cộng lượng tài nguyên rất lớn (20k–200k mỗi loại) dễ gây tràn kho **Thành trì** chính ngoài ý muốn, nên hai loại này được cố ý giữ ngoài phạm vi.
- **Thêm tab riêng hoặc nút Start/Stop + dòng trạng thái riêng**: Người dùng chỉ cần 2 checkbox bật/tắt nhanh ngay trong *Điều khiển Nội Chính*; tích ít nhất 1 mục thì tự chạy khi tài khoản online, bỏ tích cả 2 thì tự dừng.

## Consequences

- Không tự thêm `welfare` vào danh sách `_resume_tasks` khi hết hạn phiên: mỗi lần đăng nhập hoặc gia hạn phiên thành công, hệ thống tự đồng bộ trạng thái `welfare` theo 2 checkbox trong hồ sơ (`initial_delay` bằng `interval_seconds` để tránh gọi HTTP tức thời trong luồng đăng nhập).
- Khi dừng do `SessionExpiredError`, tác vụ không gửi `closing: true` để tránh gọi thêm API trên phiên đã chết; mọi lỗi mạng trong `on_stop()` đều được nuốt an toàn.
- Nếu ngân khố Vàng **Thành trì** chính chưa đủ chỗ (`needsGoldRoom > 0`), tác vụ tạm bỏ qua **Bổng lộc**, chỉ ghi nhật ký một lần cho mỗi cặp `(day, needsGoldRoom)` và kiểm tra lại mỗi 60 giây.
