# Tách kho lưu cookie phiên cục bộ mã hóa DPAPI

Chúng tôi tách cookie phiên đăng nhập sang tệp `session_store.json` riêng biệt (loại trừ khỏi `gui_settings.json` và git) và mã hóa nội dung bằng Windows DPAPI (`CryptProtectData`/`CryptUnprotectData` qua `ctypes`, fallback quyền tệp `0600` trên hệ điều hành khác). Nhờ vậy công cụ tự khôi phục phiên khi mở lại mà không phải đăng nhập trình duyệt lặp lại, trong khi `gui_settings.json` vẫn không bao giờ chứa thông tin nhạy cảm.

## Considered Options

- **Chỉ giữ cookie trong RAM**: An toàn nhất khi tắt app nhưng buộc người dùng phải mở trình duyệt vượt Turnstile mỗi lần khởi động lại công cụ.
- **Lưu cookie dạng văn bản thuần trong `gui_settings.json`**: Trộn lẫn dữ liệu nhạy cảm với cấu hình thông thường và làm lộ phiên nếu tệp cài đặt bị chia sẻ.
- **Dùng thư viện `keyring` / `cryptography`**: Tăng phụ thuộc ngoài không cần thiết khi Windows đã cung cấp sẵn DPAPI.

## Consequences

- Phiên đã lưu chỉ giải mã được dưới đúng tài khoản Windows đã tạo ra nó; nếu tệp bị hỏng hoặc chuyển sang máy khác, công cụ sẽ bỏ qua gọn và yêu cầu đăng nhập lại.
- Khi người dùng bấm Đăng xuất hoặc xóa tài khoản, cookie tương ứng trong `session_store.json` sẽ bị xóa ngay lập tức.
