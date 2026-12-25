# Tách tác vụ Gọi Man và quy tắc tiêu hao Man tộc lệnh

Chúng tôi tách **Gọi Man** thành tác vụ độc lập (`GoiManTask`, `GoiManProfile`, `GoiManBaseConfig`) chạy song song với **Bình Man** (`BinhManTask`), cùng dùng chung `TargetLockRegistry` trên `AccountSession` (với tiền tố chủ khóa `goiman:{base_id}` để không gỡ nhầm khóa của **Bình Man** khi hai tác vụ chạy cùng một **Căn cứ**), `ManMapScanner`, `FestivalQuotaTracker`, `OrderGuard` và `BattleMonitorTask`. Cả **Thành trì** lẫn **Doanh trại** đều được hỗ trợ làm **Căn cứ** (với **Doanh trại** dùng `from_city_id` để quản quân và đọc túi đồ, lược bỏ di dời trại vì mục tiêu được kéo sát về cạnh trại).

Khác với cách lập chỉ mục 10.201 khung của `auto-linhvuong-tq`, API `GET /api/map/settlements/overview` của D-Game: Thiên Hạ đã trả sẵn toàn bộ `patrols` trên Sơn Hà Đồ 512×512 trong một lượt nên **Gọi Man** tái sử dụng quét 2 tầng `overview` → `sector`, bỏ qua mục tiêu đang giao chiến (`fighting: true`) và ưu tiên nguồn **nằm ngoài bán kính các Căn cứ Bình Man đang bật** (chỉ lấy bãi trong vùng nếu bên ngoài không còn mục tiêu). Ô đích sát **Căn cứ** dùng `DestTileRotator` (ưu tiên vòng 1 xáo trộn không lặp hết chu kỳ rồi mở rộng đến `near_radius`, mặc định `6` ô, phạm vi `1..20`), lọc sơ ô chiếm chỗ từ `overview` và giới hạn tối đa `12` lượt kiểm tra `GET /api/map/man-camps/move` trước khi gửi `POST /api/map/man-camps/move`.

Mọi thao tác dùng **Man tộc lệnh** (`man-token:basic` Lv.1–3, `man-token:medium` Lv.4–5, `man-token:advanced` Lv.6–7 đọc từ `state.services.bagStock`) tuân thủ bốn chốt an toàn: (1) tuyệt đối không tự mua lệnh bằng DCoin; (2) ưu tiên đánh bãi có sẵn chưa giao chiến trong `near_radius` trước khi kéo mới; (3) chỉ gửi lệnh kéo sau khi toàn bộ **Đội quân** đã sẵn sàng xuất kích ngay (rảnh, đủ quân/ngưỡng an toàn, không trọng thương hoặc đã lọc theo `skip_wounded`, và đạt đủ **Sĩ khí tối thiểu**), sau đó xuất quân ngay trong cùng chu kỳ; (4) hỗ trợ chọn **Tài khoản Gọi hộ** ở cấp toàn cục trong `GoiManProfile` bằng cách tái sử dụng phiên cookie đã đăng nhập sẵn của **Hồ sơ Tài khoản** khác cùng máy chủ (không nhập/lưu mật khẩu), cho phép xoay vòng fallback sang bậc mục tiêu khác còn lệnh nhưng dừng cứng và tuyệt đối không fallback về tài khoản chính khi mọi bậc đều hết lệnh hoặc phiên gọi hộ hết hạn (`SessionExpiredError` / HTTP 401).

## Considered Options

- **Gộp Gọi Man vào `BinhManTask`**: Trộn lẫn cơ chế kéo mục tiêu tiêu hao đạo cụ trả phí, `near_radius`, `DestTileRotator` và **Tài khoản Gọi hộ** vào vòng quét/dời trại của **Bình Man**.
- **Sao chép `WorldMapIndex` từ `auto-linhvuong-tq`**: Dư thừa chi phí lưu trữ và đồng bộ khi `GET /api/map/settlements/overview` đã bao phủ toàn bộ Sơn Hà Đồ 512×512 trong một request.
- **Nhập mật khẩu riêng cho Tài khoản Gọi hộ**: Trái với kiến trúc **Phiên Trình duyệt** / **Kho Phiên cục bộ** không lưu mật khẩu của công cụ và dễ gây đá cookie phiên đang mở.
- **Tự động fallback về tài khoản chính khi Tài khoản Gọi hộ hết lệnh hoặc lỗi phiên**: Gây hao hụt **Man tộc lệnh** ngoài ý muốn trên túi đồ tài khoản chính.

## Consequences

- Khi bật nhiều loại mục tiêu (gồm 7 bộ tộc **Trại Man** và 2 **Quân hội** qua `FestivalQuotaTracker`), **Gọi Man** xoay vòng round-robin và tự bỏ qua loại hết lệnh (`bagStock == 0`) hoặc bị máy chủ từ chối (`allowed: false`).
- `GoiManTask` dùng chung `TargetLockRegistry` với `BinhManTask` thông qua tiền tố `goiman:{base_id}`, và cập nhật khóa sang `moved.id` (thả khóa ID nguồn nếu khác) ngay sau khi kéo thành công.
- Đồng bộ đầy đủ trên cả **Web Dashboard** (tab **Gọi Man** sao chép bố cục **Bình Man**, kèm huy hiệu tồn kho 3 bậc lệnh, **Quét thử** và chọn **Tài khoản Gọi hộ**), **Desktop GUI** (`gui.py`) và **CLI** (`cli.py`).
- Các tùy chọn `auto_claim_emblems` trên **Gọi Man** mặc định tắt để tránh gửi trùng nhịp nếu người chơi đã bật bên **Bình Man**.
