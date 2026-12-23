# Biên chế Chung Bộ/Kỵ/Cung song song Định mức theo từng đội

Mở rộng từ [ADR 0011](0011-thao-phat-army-roster-and-auto-refill.md), chúng tôi bổ sung chế độ **Biên chế Chung** (`refill_mode="shared"`) song song với chế độ *Theo từng đội* (`refill_mode="per_squad"`, mặc định để tương thích ngược toàn bộ hồ sơ JSON cũ). Cấu hình **Biên chế Chung** (`shared_targets`) chỉ gồm 3 binh chủng (*Bộ binh*, *Kỵ binh*, *Cung thủ*) áp dụng chung cho toàn bộ các **Đội quân** đã chọn trong Thảo phạt, và có thể thực thi tự động trong chu kỳ `ThaoPhatTask` lẫn thủ công qua nút *Áp dụng biên chế chung* (Web, Desktop GUI và CLI).

Chế độ mới giữ nguyên nguyên tắc không phá hủy: tuyệt đối không cắt giảm quân thừa, không tháo bỏ *Công thành xa* đang có và không tự tháo/đổi/gắn **Quân giới** đang mặc. Khi tổng mục tiêu vượt sức chứa của Võ tướng (hoặc khi tổng phần thiếu sau bước co đầu tiên vẫn vượt chỗ trống còn lại `spare_load` do quân thừa / *Công thành xa* đang chiếm chỗ), hệ thống tự co phần bù theo đúng tỷ lệ (làm tròn phần dư lớn nhất) cho vừa khít sức chứa và coi là đã hoàn tất biên chế cho đội đó.

## Considered Options

- **Xóa hẳn `squad_targets` để chỉ dùng Biên chế Chung**: Phá vỡ tương thích hồ sơ cũ và mất khả năng đặt vai trò riêng cho từng tướng khi người chơi cần.
- **Biên chế đúng khớp (giảm quân thừa & tháo Công thành xa về kho dự bị)**: Không phù hợp ý định người dùng (dễ làm hụt quân số đội hình chính hoặc mất biên chế *Công thành xa* đã chuẩn bị sẵn).
- **Chặn xuất quân khi một đội có sức chứa nhỏ hơn Biên chế Chung**: Làm kẹt cả đạo quân Thảo phạt chỉ vì 1 Võ tướng cấp thấp hơn.

## Consequences

- Dùng tên trường `refill_mode` (`"per_squad"` | `"shared"`) để tránh xung đột với `target_mode` của chiến thuật phân bổ mục tiêu trong `BattleProfile` / `ThaoPhatTask`.
- Giữ nguyên thứ tự khóa cứng của `ThaoPhatTask`: **Tự san đều quân → Tự bù / Biên chế → Tự luyện sĩ khí → Xuất quân**.
- Trong chế độ `shared`, các đội bị co theo sức chứa hoặc theo `spare_load` vẫn được tính là `complete=True` (không bị chặn vì `capacity_blocked`); chỉ còn bị chờ khi thiếu kho dự bị, thiếu tồn kho **Quân giới** đang mặc, hoặc đội đang `training`/`fighting` (riêng nút thủ công vẫn áp dụng ngay cho các đội nhàn rỗi và báo rõ các đội đang bận bị bỏ qua).
