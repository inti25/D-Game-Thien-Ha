# Tách tác vụ Chế tạo Quân giới (`craft`) đa thành và cơ chế lập lịch xưởng không hàng đợi

Chúng tôi triển khai **Chế tạo Quân giới** thành tác vụ nền độc lập `craft` (`dthienha/tasks/craft.py`, cấu hình tại `profile.craft`, tab riêng `⚒️ Quân Giới` trên Web Dashboard và Desktop GUI, lệnh CLI `dthienha craft`) chạy đa thành giống `BuildingTask`. Vì máy chủ trò chơi không hỗ trợ hàng đợi chế tạo cũng như tăng tốc bằng Coin (mỗi xưởng chính hoặc lô đất phụ `copy = 101..106` ở thành cấp 3 chỉ chạy một mẻ tại một thời điểm và chỉ cho hủy không hoàn tài nguyên), mỗi lượt `CraftTask` gửi tối đa một lệnh rồi ngủ ngắn 3 giây để đồng bộ lại tài nguyên thực tế trước khi giao xưởng rảnh tiếp theo.

Định mức trên từng dòng **Quy hoạch Quân giới** dùng một trường thống nhất `target_count`: đặt `0` để chế liên tục và đặt `> 0` làm mục tiêu tồn kho (`tồn_kho + đang_chế >= target_count`), kết hợp cờ `keep_monitoring` (mặc định tắt để tự hoàn tất quy hoạch như Xây dựng/Nghiên cứu), cặp ngưỡng cỡ mẻ `min_batch_size`/`max_batch_size`, và 5 mức **Dự trữ Tài nguyên**.

## Considered Options

- **Gộp chế tạo quân giới vào `BuildingTask` hoặc `ThaoPhatTask`**: Khiến vòng đời, chu kỳ ngủ, cooldown tài nguyên và nhật ký của việc rèn trang bị bị trộn lẫn với xây dựng hoặc đánh ải.
- **Dùng hạn mức "chế thêm N món" đếm ngược sau mỗi lệnh**: Dễ chế thừa khi dừng/chạy lại bot, mất kết nối hoặc khi người chơi đã chế thêm thủ công trong game.
- **Tách riêng checkbox "chế liên tục" bên cạnh ô mục tiêu**: Tăng rối giao diện và dễ phát sinh trạng thái mâu thuẫn; quy ước `0 = liên tục` khớp trực tiếp với `max_runs = 0` ở Thảo phạt.
- **Không có lớp bảo vệ tài nguyên**: Khi bật chế liên tục, xưởng quân giới có thể tiêu sạch Vàng/Lương khiến Xây dựng, Nghiên cứu, Luyện sĩ khí và An dân bị đình trệ.

## Consequences

- `CraftTask` tận dụng toàn bộ xưởng rảnh cùng loại trong thành (kể cả xưởng lô đất phụ ở thành cấp 3 khi không nằm trong hàng đợi xây dựng); xưởng cấp thấp tự động nhận món phù hợp điều kiện mở khóa thay vì đứng chờ món cấp cao hơn đứng trước trong danh sách.
- Mẻ đang chế luôn được tách khỏi tác vụ luyện sĩ khí trong `services.military.jobs` bằng bộ lọc `workshop in WORKSHOP_CATALOG`.
- Chế tạo thủ công qua giao diện không áp dụng ngưỡng **Dự trữ Tài nguyên** của tác vụ nền vì người chơi chủ động bấm lệnh; hủy mẻ chế tạo luôn kèm hộp thoại xác nhận cảnh báo không hoàn tài nguyên.
