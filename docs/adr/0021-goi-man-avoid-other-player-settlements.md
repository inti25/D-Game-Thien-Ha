# Né Thành trì cấp 3+ và Doanh trại người chơi khác khi Gọi Man

Khi **Gọi Man** chọn mục tiêu nguồn để kéo bằng **Man tộc lệnh**, công cụ quét chi tiết sector 32×32 quanh ứng viên **Trại Man** hoặc **Quân hội** và chặn cứng mọi bãi nằm trong **Vùng né Thành khác** (Chebyshev tới mép ngoài `origin` + `mapSide`, mặc định `2` ô, cấu hình toàn cục `avoid_other_city_radius` trong `0..20`, `0` = tắt) tính quanh **Thành trì** cấp `>= 3` (không tính thành đang dựng) và mọi **Doanh trại** không thuộc danh bạ **Hồ sơ Tài khoản** cùng máy chủ. Bước đánh trực tiếp bãi có sẵn trong `near_radius` và tính năng Quét thử (1 request `overview`) giữ nguyên không bị lọc.

Khác với dữ liệu cụm `overview.settlements` không cho biết tọa độ/cấp chính xác từng công trình, kiểm tra sector 32×32 theo vùng `[mx - R - 2, mx + R] × [my - R - 2, my + R]` tái sử dụng chính cache sector vừa giải mã mục tiêu (không tốn thêm request khi Man nằm sâu trong sector và chỉ đọc tối đa 1–3 sector kề khi Man sát rìa, đồng thời vẫn bắt trọn thành cấp 3 kích thước 3×3 nằm vắt qua biên sector). Công trình có `own == true` hoặc có `login` khớp (không phân biệt hoa/thường) với `username` hoặc `user.login` hiện tại của bất kỳ **Hồ sơ Tài khoản** cùng máy chủ nào trong `gui_settings.json` được tự động miễn trừ mà không cần danh sách nhập tay.

## Considered Options

- **Dùng `overview.settlements` để lọc toàn bộ `map_counts`**: `GET /api/map/settlements/overview` gom nhóm thành trì theo cụm (`count`), thiếu tọa độ từng ô, cấp thành và chủ sở hữu nên không đủ chính xác để xác định bãi sát thành.
- **Né cả Thành trì cấp 1–2 của người chơi khác**: Gây loại bỏ quá nhiều bãi nguồn ở khu vực tân thủ/vệ tinh dù người chơi không thường gọi Man về sát thành cấp thấp.
- **Ưu tiên mềm (fallback kéo bãi sát thành khác khi hết bãi sạch)**: Trái mục tiêu tránh cướp Man của người chơi khác và dễ làm hao **Man tộc lệnh** vào mục tiêu tranh chấp.
- **Thêm ô nhập tay whitelist tên Thành chủ**: Dư thừa thao tác cấu hình khi danh bạ **Hồ sơ Tài khoản** cùng máy chủ (`gui_settings.json`) đã phản ánh sẵn các tài khoản của người dùng.

## Consequences

- Khi toàn bộ mục tiêu thuộc các loại đang bật đều nằm trong **Vùng né Thành khác**, `GoiManTask` xoay vòng sang loại mục tiêu khác còn bãi sạch; nếu không còn bãi sạch nào, tác vụ không tiêu hao **Man tộc lệnh**, ghi log số bãi đã bỏ qua và trả trạng thái `skipped_near_other_city`.
- Việc miễn trừ dựa trên `username` và `user.login` sống (nếu tài khoản đã đăng nhập trong phiên) nên vẫn nhận diện đúng **Hồ sơ Tài khoản** đã đổi tên Thành chủ trong game; trên CLI, `user.login` của các tài khoản khác chỉ có hiệu lực nếu trùng `username` vì CLI không giữ đồng thời phiên các tài khoản đó.
- Đồng bộ tùy chọn `avoid_other_city_radius` trên cả **Web Dashboard**, **Desktop GUI** và **CLI** (`--avoid-other-radius`).
