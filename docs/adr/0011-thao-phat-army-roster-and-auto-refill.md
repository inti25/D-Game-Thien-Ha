# Biên chế Quân đội Thảo phạt, Định mức theo đội và San đều Quân

Chúng tôi tích hợp đầy đủ **Biên chế Quân đội** và **San đều Quân** trực tiếp vào mô-đun Thảo phạt (`dthienha/military.py`, `ThaoPhatProfile`, `ThaoPhatTask`, `runtime.py`, Web Dashboard, Desktop GUI và CLI) với đầy đủ 5 thao tác Binh Trường: `save-army`, `equip`, `release-army`, `recruit-troops` và `transfer-troops`. **Định mức Biên chế** được lưu riêng theo từng `army_id` (`squad_targets`) thay vì dùng chung một khuôn cho mọi đội, đồng thời mặc định chỉ bù phần thiếu (`target > current`) và tạm chờ xuất kích nếu chưa bù đủ 100% (kèm cờ tùy chọn `allow_partial_refill`).

Thứ tự xử lý trong mỗi chu kỳ `ThaoPhatTask` khi ở thành được khóa cứng là: **Tự san đều quân (`transfer-troops`) → Tự bù quân (`recruit-troops` + `save-army`) → Tự luyện sĩ khí (`train-army`) → Xuất quân (`launch-campaign`)**. Lý do là san đều quân trước giúp tận dụng quân thừa sẵn có giữa các đội (tránh bù/chiêu binh dư thừa), đồng thời máy chủ trò chơi khóa `save-army`, `release-army` và `transfer-troops` khi **Đội quân** đang trong trạng thái `training`, `fighting` hoặc ở ngoài thành. Trong nền, tác vụ tuyệt đối không tự ý tháo hoặc đổi **Quân giới** đang mặc (kể cả khi kho thiếu đồ hoặc *Công thành xa* thiếu Lõi); việc chỉnh `equip` chỉ do người chơi thực hiện chủ động.

## Considered Options

- **Dùng một định mức binh chủng chung cho tất cả đội quân đã tick**: Không phù hợp khi các Võ tướng có sức chứa khác nhau (`level` + khoa kỹ *Thống lĩnh*) hoặc mỗi đội đảm nhận vai trò/binh chủng riêng.
- **Tự động tháo/hạ bậc Quân giới khi thiếu kho để bù đủ quân số**: Gây mất kiểm soát trang bị chiến đấu và có thể làm giảm mạnh sức mạnh đội hình ngoài ý muốn.
- **Luyện sĩ khí trước rồi mới bù/chuyển quân**: Bị máy chủ chặn do khóa `training`, đồng thời quân mới bổ sung sẽ kéo tụt sĩ khí đội nếu không bù trước.
- **Gộp giải ngũ quân dự bị (`discharge-troops`) vào cùng đợt**: Thao tác này hiếm dùng và mang tính hủy quân về dân nhàn rỗi, không phục vụ vòng lặp Thảo phạt nên được giữ ngoài phạm vi đợt này; riêng `transfer-troops` được đưa vào để phục vụ **San đều Quân** thực chiến.

## Consequences

- Nếu đội đã tick đang `training` dở mà lại thiếu quân (khi bật `auto_refill` và không bật `allow_partial_refill`) hoặc lệch quân `>= 2` (khi bật `auto_balance`), tác vụ sẽ chờ lượt luyện kết thúc rồi mới bù/chuyển quân trước khi xuất kích.
- **San đều Quân** chỉ chuyển binh lính giữa các đội cùng nhóm tương thích **Quân giới** (hoặc chuyển sang đội đang có `0` quân binh chủng đó), bị chặn trên bởi sức chứa còn trống của Võ tướng và luôn giữ lại ít nhất 1 quân tổng trên đội chuyển (`release=false`).
- Cờ `auto_recruit` được nâng cấp để chiêu đúng phần thiếu thực tế theo **Định mức Biên chế** sau khi trừ kho dự bị và 2 ngưỡng dự trữ (`recruit_reserve_pop`, `recruit_reserve_gold`); hồ sơ JSON cũ vẫn đọc tương thích.
- `discharge-troops` nằm ngoài phạm vi triển khai đợt này.
