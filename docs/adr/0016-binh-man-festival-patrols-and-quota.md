# Gộp Quân hội sự kiện vào Bình Man và quản lý hạn mức lượt

Chúng tôi bổ sung hai mục tiêu **Quân hội** của sự kiện *Đêm hội Trường Giang* (`vd27-snow` — **Tuyết Khấu**, `vd27-wind` — **Hắc Phong Kỵ**) trực tiếp vào `MAN_CATALOG` và `BinhManTask` thay vì tách thành tác vụ độc lập, vì cả hai dùng chung bản đồ `patrols` Sơn Hà Đồ, chung `kind="man"` trong dữ liệu sector và chung lệnh xuất quân `launch-campaign` với 7 bộ tộc **Trại Man**.

Để tránh xuất quân lỗi hoặc dời **Doanh trại** uổng công khi hết lượt hay ngoài thời gian sự kiện, `BinhManTask` chủ động đọc hạn mức qua `GET /api/festival` (có cache ngắn, làm mới ngay sau khi xuất quân, trận kết thúc hoặc bị từ chối) và trừ tạm 1 lượt trong cùng chu kỳ điều phối đa **Căn cứ**. Khi cùng bật cả **Quân hội** và **Trại Man**, bộ quét ưu tiên **Quân hội** còn lượt trước trong bán kính căn cứ (chọn mục tiêu gần nhất giữa Tuyết Khấu và Hắc Phong Kỵ) rồi tự động chuyển sang **Trại Man** gần nhất khi hết lượt hoặc không có mục tiêu Quân hội.

## Considered Options

- **Tách tác vụ riêng cho Quân hội**: Trùng lặp gần như toàn bộ logic quét Sơn Hà Đồ, điều phối đa **Căn cứ**, **Khóa mục tiêu**, dời **Doanh trại**, bù quân và giám sát chiến trường với `BinhManTask`.
- **Xuất quân không kiểm tra hạn mức và chờ máy chủ báo lỗi**: Dễ spam request lỗi, làm **Doanh trại** dời áp sát mục tiêu vô ích và làm nhiễu nhật ký khi hết lượt hoặc hết sự kiện.
- **Giữ thuần quy tắc mục tiêu gần nhất không phân biệt loại**: Vì chỉ có 100 đạo **Quân hội** trên toàn bản đồ nên các **Căn cứ** hầu như chỉ đánh **Trại Man** gần nhà và bỏ lỡ hạn mức quà sự kiện mỗi ngày.

## Consequences

- `BinhManTask` chỉ gọi `GET /api/festival` khi có ít nhất một **Căn cứ** đang bật chọn **Quân hội**, tránh phát sinh request thừa với cấu hình **Trại Man** thuần.
- Khi một **Căn cứ** chỉ chọn **Quân hội** và hết lượt hoặc ngoài sự kiện, tác vụ vẫn chạy (chỉ ghi log một lần rồi nghỉ chu kỳ 60 giây) để tự động tiếp tục khi sang ngày mới hồi lượt.
- Nếu `GET /api/festival` gặp lỗi tạm thời, chỉ phần **Quân hội** bị tạm bỏ qua; các **Trại Man** thường vẫn hoạt động bình thường.
- Các tính năng khác của sự kiện (*Đèn Sao*, *Cửa hàng Hoa Đăng*, *Man tộc lệnh*) nằm ngoài phạm vi quyết định này.
