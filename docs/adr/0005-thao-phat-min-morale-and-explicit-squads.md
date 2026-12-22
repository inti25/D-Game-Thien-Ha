# Tách rời Sĩ khí tối thiểu khỏi Mục tiêu Luyện Sĩ khí và bắt buộc chọn đội quân Thảo phạt

Chúng tôi tách **Sĩ khí tối thiểu** (`min_morale`, `20..100`) khỏi **Mục tiêu Luyện Sĩ khí** (`train_morale_goal`, `0 | 60 | 80 | 100`) trong `ThaoPhatProfile` và `ThaoPhatTask`, đồng thời bắt buộc người dùng tick chọn tường minh danh sách đội quân xuất kích (`army_ids`). Khi toàn bộ đội quân đã chọn đạt `morale >= min_morale` (kể cả đội đang huấn luyện dở nhưng vẫn đóng quân trong thành), tác vụ xuất quân ngay thay vì chờ luyện xong tới `train_morale_goal`.

## Considered Options

- **Gộp ngưỡng xuất quân theo `max(min_morale, train_morale_goal)` và chờ luyện xong mới xuất quân**: Làm người dùng không thể đặt ngưỡng xuất quân thấp hơn gói luyện (ví dụ xuất quân ở sĩ khí `60` khi đang chọn gói luyện `100`).
- **Cho phép xuất quân một phần (chỉ các đội đã đủ sĩ khí)**: Phá vỡ đội hình dự kiến khi đi ải khó; người dùng chọn chờ đủ toàn bộ các đội đã tick rồi mới xuất kích cùng lúc.
- **Tự lấy toàn bộ đội trong thành khi `army_ids` rỗng**: Dễ kéo nhầm đội đang luyện dở, đội giữ thành hoặc đội ngoài ý muốn.

## Consequences

- `min_morale` là cổng kiểm tra sĩ khí duy nhất cho xuất quân và tự luyện sĩ khí; nếu `train_morale_goal > 0` và nhỏ hơn `min_morale`, auto-train tự nâng gói luyện lên mốc hợp lệ nhỏ nhất (`60`, `80`, hoặc `100`) đạt `>= min_morale` để tránh kẹt vòng lặp.
- Hồ sơ hoặc lệnh CLI để trống `army_ids` sẽ dừng an toàn với trạng thái `no_army_selected` thay vì tự động lấy toàn bộ đội quân.
- Nút bấm thủ công **Luyện sĩ khí** độc lập với `min_morale`: luôn luyện các đội đã tick đang rảnh theo đúng `train_morale_goal` (hoặc 1 lượt nếu `train_morale_goal == 0` và sĩ khí `< 100`).
