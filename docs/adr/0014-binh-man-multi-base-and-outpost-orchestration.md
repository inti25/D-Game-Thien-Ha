# Bình Man đa căn cứ và điều phối Doanh trại

Chúng tôi tách **Bình Man** thành tác vụ độc lập (`BinhManTask` theo `MAN_CATALOG`) chạy song song với **Thảo phạt** (`ThaoPhatTask` theo `CAMPAIGN_CATALOG`), cùng dùng chung `OrderGuard` và `BattleMonitorTask`. Việc quét bản đồ dùng mô hình 2 tầng (`overview` → `sector`) để đọc toàn bộ vị trí tuần tra `patrols` trên Sơn Hà Đồ 512×512 trong một lượt rồi chỉ truy vấn sector chứa ứng viên, kết hợp **Khóa mục tiêu** và quy tắc **Ưu tiên Căn cứ gần nhất** giữa các **Căn cứ** đang bật.

Đối với **Doanh trại**, game không cho chiêu binh/biên chế tại trại và mỗi lệnh `launch-campaign` chỉ nhận các **Đội quân** thuộc cùng một thành quản quân (`fromCity`). Vì vậy mỗi **Doanh trại** trong cấu hình Bình Man gắn với đúng một `from_city_id`, dời trại theo kiểu không chặn luồng (`GET /api/outposts/quote` kèm dò xoắn ốc ô trống rồi `POST /api/outposts/order` chờ `job.due`), luyện sĩ khí bằng `train-hall` theo suất Tướng phủ (`1 + hall_level // 8`) và Lương kho trại, và tự điều quân về thành quản quân để bù quân khi tụt dưới ngưỡng an toàn rồi điều trở lại trại.

## Considered Options

- **Gộp Bình Man vào `ThaoPhatTask`**: Trộn lẫn cấu hình đơn thành của Thảo phạt với đa căn cứ/di trại/chữa trị của Bình Man và cản trở việc chạy đồng thời hai tác vụ.
- **Quét toàn bộ sector 16×16 trên Sơn Hà Đồ**: Tốn tới 256 request mỗi chu kỳ trong khi `map/settlements/overview` đã trả sẵn toàn bộ `patrols`.
- **Dời trại đồng bộ (sleep chờ `job.due`)**: Làm kẹt toàn bộ các **Căn cứ** khác trong cùng tài khoản mỗi khi một **Doanh trại** đang di chuyển.
- **Cho phép trộn nhiều thành quản quân trong một Doanh trại**: Không khớp ràng buộc của `launch-campaign` trong bundle trò chơi.

## Consequences

- `BinhManTask` chạy non-blocking trên mọi **Căn cứ** và tính thời gian chờ tiếp theo theo giá trị nhỏ nhất của các mốc `due` giữa trận đấu, hành trại và huấn luyện.
- Mọi thao tác chữa trọng thương tự động chỉ gửi `option="normal"` (24 giờ miễn phí), tuyệt đối không tự tiêu 50 Coin gọi Thần Y.
- Tách riêng **Man tộc lệnh** (kéo **Trại Man** tiêu hao đạo cụ trả phí) khỏi đợt triển khai Bình Man này.
