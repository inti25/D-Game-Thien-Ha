# Đăng nhập trình duyệt qua Chrome/Edge sẵn có và CDP

Chúng tôi chọn khởi chạy trình duyệt Chrome hoặc Edge có sẵn trên máy người dùng và giao tiếp qua Chrome DevTools Protocol (CDP) bằng client WebSocket localhost thuần Python để trích xuất cookie sau khi người dùng tự hoàn tất Cloudflare Turnstile. Cách này tránh phải tải thêm trình duyệt nặng, tránh gắn các cờ tự động hóa dễ khiến Turnstile chặn lặp, và không thêm phụ thuộc bên ngoài nào vào dự án.

## Considered Options

- **Playwright (`channel="chrome"` / `"msedge"`)**: API tiện lợi nhưng cần cài thêm driver/gói nặng và dễ bị Cloudflare nhận diện cờ tự động hóa.
- **Nhúng WebView2 (`pywebview`)**: Giao diện popup gọn trên Windows nhưng khó gắn proxy riêng cho từng tài khoản và phụ thuộc nền tảng Windows.
- **Yêu cầu người dùng tự mở DevTools copy Cookie thủ công**: Vẫn giữ làm phương án dự phòng, nhưng trải nghiệm sử dụng kém hơn nhiều.

## Consequences

- Máy người dùng cần cài sẵn Google Chrome, Microsoft Edge, Chromium hoặc Brave.
- Mỗi tài khoản dùng một thư mục `--user-data-dir` riêng trong `browser_profiles/` để tách biệt phiên và đáp ứng yêu cầu remote debugging của Chrome hiện đại.
- HTTP/HTTPS proxy có user/password được tự động xác thực qua sự kiện `Fetch.authRequired` của CDP; riêng SOCKS5 có mật khẩu không được Chrome hỗ trợ trực tiếp nên sẽ báo lỗi rõ ràng.
