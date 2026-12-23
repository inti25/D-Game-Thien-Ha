# Giao diện bảng đa thành gom nhóm và đồng bộ bảo toàn trong lõi

Chúng tôi tổ chức cả Web Dashboard lẫn Desktop GUI theo bố cục bảng đa thành của `auto-linhvuong-tq` (gộp Xây dựng và Nghiên cứu vào tab `Nội Chính & Nghiên Cứu`, gom nhóm công trình cùng loại, luôn hiển thị đủ 21 khoa kỹ) và đặt toàn bộ logic hợp nhất **Đồng bộ Bảo toàn** (`merge_city_building_plans`, `merge_research_plans`, `sync_city_buildings`, `sync_technologies`) trong lõi `dthienha` để hai giao diện dùng chung một hành vi duy nhất.

## Considered Options

- **Giữ form nhập tay `+ Thêm công trình` / `+ Thêm khoa kỹ` từng dòng**: Đơn giản nhưng bất tiện khi quản lý nhiều thành hoặc theo dõi cấp hiện tại so với cấp mục tiêu.
- **Tự viết logic hợp nhất dữ liệu riêng ở JavaScript và Tkinter**: Dễ lệch hành vi bảo toàn thứ tự ưu tiên, làm mất cấu hình thành khác hoặc xử lý thiếu lô đất phụ (`copy >= 101`).
- **Ghi đè toàn bộ kế hoạch mỗi lần bấm Tải lại từ server**: Sẽ xóa sạch `Cấp MT`, checkbox và thứ tự ưu tiên mà người chơi đã cấu hình.

## Consequences

- Mỗi khi tải công trình theo thành hoặc tải 21 khoa kỹ, hồ sơ luôn giữ nguyên `Cấp MT`, trạng thái bật/tắt và thứ tự ưu tiên đã đặt; chỉ cập nhật `Cấp HT` và nối thêm công trình mới xây (mặc định tắt) vào cuối danh sách.
- Mọi tính năng (Xây dựng, Nghiên cứu, Thảo phạt) dùng nút toggle riêng thay vì cặp nút tổng chạy/dừng tất cả để tránh thao tác nhầm đa tác vụ.
- Phạm vi `Cấp MT` giữ đúng giới hạn `1..35` của D-Game: Thiên Hạ và không đưa các nút đặc thù chỉ có ở Linh Vương (dỡ bỏ cấp 0, xây liên tục, di trại, bình man, gọi man).
- Giới hạn về *bình man* và *di trại* ở trên đã được thay thế một phần bởi [ADR 0014](0014-binh-man-multi-base-and-outpost-orchestration.md); riêng *gọi man* (**Man tộc lệnh**) vẫn nằm ngoài phạm vi hiện tại.
