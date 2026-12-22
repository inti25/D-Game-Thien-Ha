# Tách lõi chiến thuật và giám sát chiến trường dùng chung

Chúng tôi tách toàn bộ thuật toán phân bổ mục tiêu, ma trận tương khắc đội hình 5×5 và logic ra lệnh từng hiệp sang mô-đun lõi `dthienha/battle.py`, lưu cấu hình chiến thuật tập trung tại `profile.battle`, và dùng chung giữa `BattleMonitorTask` với `ThaoPhatTask` thông qua bộ chống gửi trùng lệnh `OrderGuard`. Nhờ vậy chiến thuật phân bổ đều quân và chỉnh đội hình khắc chế luôn áp dụng thống nhất cho mọi chiến trường, kể cả khi người dùng không bật giám sát thủ công.

## Considered Options

- **Để logic phân bổ và khắc chế nằm riêng trong `ThaoPhatTask`**: Không theo dõi được các trận người dùng tự mở hoặc chiến trường mới ngoài Thảo phạt, và dễ phải sao chép logic khi mở rộng giao diện.
- **Lưu cấu hình chiến thuật tách biệt ở cả `thao_phat` và `battle`**: Gây lệch thiết lập giữa 2 tab và khiến người dùng phải chỉnh trùng lặp cùng một chiến thuật ở hai nơi.

## Consequences

- `profile.battle` là nguồn cấu hình chiến thuật duy nhất cho mọi tác vụ giao chiến; hồ sơ cũ chưa có mục `battle` sẽ tự động kế thừa cấu hình chiến thuật từ `thao_phat`.
- Khi bật đồng thời cả `Thao Phạt` và `Giám sát Chiến trường`, `OrderGuard` bảo đảm mỗi đạo quân chỉ gửi đúng một lệnh trên mỗi hiệp đấu.
- Thay đổi chiến thuật trên tab `Chiến Trường` có hiệu lực ngay ở hiệp kế tiếp thông qua `battle_config_getter` mà không cần khởi động lại tác vụ.
