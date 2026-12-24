# Tính Thời gian Hành quân và luyện sĩ khí song song trong Bình Man

Chúng tôi bổ sung công thức **Thời gian Hành quân** một chiều khớp chính xác bundle trò chơi (`Ee`, `op`, `Zi`, `K$`, `r1` trong `play-UDOGVGUW.js`) vào `catalog.py` và cho phép `BinhManTask` xuất quân sớm khi các **Đội quân** đang luyện sĩ khí (`train-army` tại **Thành trì** hoặc `train-hall` tại **Doanh trại**), thay vì luôn chờ luyện xong hoàn toàn rồi mới xuất kích.

Cơ chế này áp dụng mặc định cho cả **Thành trì** lẫn **Doanh trại** và tính thống nhất cả trường hợp người chơi tự bấm luyện tay. Điều kiện xuất quân sớm đòi hỏi toàn bộ **Đội quân** được chọn cùng đạt chuẩn: không bị khóa chiến đấu cơ bản, sĩ khí hiện tại tối thiểu 20 (ràng buộc cứng của game), và với mọi đội đang dưới **Sĩ khí tối thiểu** đều phải thực sự có lệnh luyện đang chạy (`due` / `trainingUntil`), có sĩ khí dự kiến khi kết thúc phiên luyện hiện tại `>= min_morale` (để không rơi vào cảnh xuất quân giữa chừng với gói *1 lượt* khi chưa đủ ngưỡng mà không bấm luyện tiếp được), đồng thời `max(thời gian luyện còn lại) + 5s < Thời gian Hành quân`.

Ngay sau khi gửi lệnh luyện sĩ khí thành công, tác vụ đọc lại trạng thái mới trong cùng chu kỳ để xét xuất quân liền nếu đã thỏa điều kiện; nếu chưa thỏa thì **không giữ Khóa mục tiêu** trong lúc chờ để **Căn cứ** khác vẫn khai thác được. Riêng với **Doanh trại** bật `auto_move_camp`, việc dời trại áp sát mục tiêu luôn được ưu tiên trước khi bắt đầu luyện mới hoặc xuất quân đường xa.

## Considered Options

- **Chỉ kiểm tra `trainingUntil < Thời gian Hành quân` mà bỏ qua sĩ khí dự kiến**: Khi người chơi chọn gói *1 lượt* (`0`), đội quân có thể xuất kích trong khi chưa đạt **Sĩ khí tối thiểu** và bị chặn không luyện tiếp được ngoài trận.
- **Giữ Khóa mục tiêu trong lúc đứng chờ luyện sĩ khí**: Gây khóa bãi chết đối với các **Căn cứ** khác trong cùng tài khoản nếu thời gian luyện còn dài.
- **Chờ thêm một chu kỳ sau khi gửi lệnh luyện mới kiểm tra xuất quân**: Làm trễ vô ích khoảng 5 giây ở những tuyến đường dài.
- **Tính `trainingUntil` cả với đội đã đạt Sĩ khí tối thiểu đang luyện thêm**: Kéo chậm thời điểm xuất kích dù toàn đội đã đủ chuẩn chiến đấu theo ngưỡng cấu hình.

## Consequences

- `BinhManTask` tiết kiệm thời gian chờ ở các mục tiêu có **Thời gian Hành quân** lớn hơn thời gian luyện sĩ khí còn lại.
- Cột **Thời gian Hành quân** trên danh sách quét mục tiêu Web Dashboard, Desktop GUI và CLI chỉ tính khi **Căn cứ** đã chọn **Đội quân** hợp lệ (hiển thị `—` nếu chưa chọn).
- Do kiểm tra đồng nhất theo `job.amount` / `job.goal`, các lệnh luyện không rõ mức tăng sĩ khí sẽ an toàn chờ hoàn tất thay vì xuất quân sớm.
